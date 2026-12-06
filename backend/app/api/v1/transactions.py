import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, DbSession, require_organization_role
from app.models.auth import AuditLog, Membership, MembershipRole, Organization
from app.models.business import Customer, Transaction
from app.schemas.transaction import RefundCreate, TransactionCreate, TransactionRead, TransactionStatusUpdate

router = APIRouter(prefix="/organizations/{organization_id}/transactions", tags=["transactions"])
ReaderRole = Depends(require_organization_role(MembershipRole.OWNER, MembershipRole.ADMIN, MembershipRole.ANALYST, MembershipRole.VIEWER))
WriterRole = Depends(require_organization_role(MembershipRole.OWNER, MembershipRole.ADMIN, MembershipRole.ANALYST))


def _read(transaction: Transaction) -> TransactionRead:
    return TransactionRead.model_validate(transaction).model_copy(update={
        "net_amount_cents": max(transaction.amount_cents - transaction.refunded_cents, 0),
    })


def _get_transaction(db: Session, organization_id: uuid.UUID, transaction_id: uuid.UUID) -> Transaction:
    transaction = db.scalar(select(Transaction).where(
        Transaction.organization_id == organization_id,
        Transaction.id == transaction_id,
    ))
    if transaction is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    return transaction


@router.get("", response_model=list[TransactionRead])
def list_transactions(
    organization_id: uuid.UUID,
    db: DbSession,
    membership: Membership = ReaderRole,
    customer_id: uuid.UUID | None = None,
    transaction_status: str | None = Query(default=None, alias="status", pattern="^(pending|succeeded|failed|cancelled|partially_refunded|refunded)$"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[TransactionRead]:
    del membership
    stmt = select(Transaction).where(Transaction.organization_id == organization_id)
    if customer_id:
        stmt = stmt.where(Transaction.customer_id == customer_id)
    if transaction_status:
        stmt = stmt.where(Transaction.status == transaction_status)
    rows = db.scalars(stmt.order_by(Transaction.purchase_at.desc()).limit(limit).offset(offset)).all()
    return [_read(row) for row in rows]


@router.post("", response_model=TransactionRead, status_code=status.HTTP_201_CREATED)
def create_transaction(
    organization_id: uuid.UUID,
    body: TransactionCreate,
    db: DbSession,
    user: CurrentUser,
    membership: Membership = WriterRole,
) -> TransactionRead:
    del membership
    customer = db.scalar(select(Customer).where(
        Customer.organization_id == organization_id,
        Customer.id == body.customer_id,
    ))
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    organization = db.get(Organization, organization_id)
    if organization.default_currency != body.currency:
        raise HTTPException(status_code=422, detail=f"Transactions must use this organization's currency ({organization.default_currency})")
    transaction = Transaction(
        organization_id=organization_id,
        customer_id=customer.id,
        amount_cents=body.amount_cents,
        currency=body.currency,
        status=body.status,
        product_name=body.product_name,
        purchase_at=body.purchase_at,
    )
    db.add(transaction)
    db.add(AuditLog(organization_id=organization_id, actor_user_id=user.id, action="transaction.created", target_type="transaction", target_id=str(transaction.id), safe_metadata={"status": transaction.status, "currency": transaction.currency}))
    db.commit()
    db.refresh(transaction)
    return _read(transaction)


@router.get("/{transaction_id}", response_model=TransactionRead)
def get_transaction(organization_id: uuid.UUID, transaction_id: uuid.UUID, db: DbSession, membership: Membership = ReaderRole) -> TransactionRead:
    del membership
    return _read(_get_transaction(db, organization_id, transaction_id))


@router.patch("/{transaction_id}", response_model=TransactionRead)
def update_transaction_status(
    organization_id: uuid.UUID,
    transaction_id: uuid.UUID,
    body: TransactionStatusUpdate,
    db: DbSession,
    user: CurrentUser,
    membership: Membership = WriterRole,
) -> TransactionRead:
    del membership
    transaction = _get_transaction(db, organization_id, transaction_id)
    if transaction.status != "pending":
        raise HTTPException(status_code=409, detail="Only pending transactions can change status")
    transaction.status = body.status
    db.add(AuditLog(organization_id=organization_id, actor_user_id=user.id, action="transaction.status_changed", target_type="transaction", target_id=str(transaction_id), safe_metadata={"status": body.status}))
    db.commit()
    db.refresh(transaction)
    return _read(transaction)


@router.post("/{transaction_id}/refunds", response_model=TransactionRead)
def refund_transaction(
    organization_id: uuid.UUID,
    transaction_id: uuid.UUID,
    body: RefundCreate,
    db: DbSession,
    user: CurrentUser,
    membership: Membership = WriterRole,
) -> TransactionRead:
    del membership
    transaction = _get_transaction(db, organization_id, transaction_id)
    remaining = transaction.amount_cents - transaction.refunded_cents
    if transaction.status not in {"succeeded", "partially_refunded"} or body.amount_cents > remaining:
        raise HTTPException(status_code=409, detail="Refund exceeds the refundable amount or transaction is not successful")
    transaction.refunded_cents += body.amount_cents
    transaction.status = "refunded" if transaction.refunded_cents == transaction.amount_cents else "partially_refunded"
    db.add(AuditLog(organization_id=organization_id, actor_user_id=user.id, action="transaction.refunded", target_type="transaction", target_id=str(transaction_id), safe_metadata={"refund_cents": body.amount_cents, "currency": transaction.currency}))
    db.commit()
    db.refresh(transaction)
    return _read(transaction)
