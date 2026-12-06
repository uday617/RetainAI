import secrets
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession, require_organization_role
from app.core.config import get_settings
from app.core.security import hash_refresh_token
from app.models.auth import AuditLog, Invitation, Membership, MembershipRole, Organization, User
from app.models.business import Transaction
from app.schemas.auth import InvitationCreate, InvitationJoin, InvitationRead, MemberRead, MemberRoleUpdate, OrganizationCreate, OrganizationRead, OrganizationUpdate
from app.services.email import send_email

router = APIRouter(prefix="/organizations", tags=["organizations"])
ReadRole = Depends(require_organization_role(MembershipRole.OWNER, MembershipRole.ADMIN, MembershipRole.ANALYST, MembershipRole.VIEWER))
AdminRole = Depends(require_organization_role(MembershipRole.OWNER, MembershipRole.ADMIN))
OwnerRole = Depends(require_organization_role(MembershipRole.OWNER))


def _org_read(org: Organization, role: MembershipRole) -> OrganizationRead:
    return OrganizationRead(id=org.id, name=org.name, role=role.value, default_currency=org.default_currency, churn_inactivity_days=org.churn_inactivity_days)


def _audit(db, org_id, user_id, action, target_type, target_id, metadata=None):
    db.add(AuditLog(organization_id=org_id, actor_user_id=user_id, action=action, target_type=target_type, target_id=str(target_id) if target_id else None, safe_metadata=metadata or {}))


@router.get("", response_model=list[OrganizationRead])
def list_organizations(db: DbSession, user: CurrentUser) -> list[OrganizationRead]:
    rows = db.scalars(select(Membership).where(Membership.user_id == user.id)).all()
    return [_org_read(row.organization, row.role) for row in rows]


@router.post("", response_model=OrganizationRead, status_code=status.HTTP_201_CREATED)
def create_organization(body: OrganizationCreate, db: DbSession, user: CurrentUser) -> OrganizationRead:
    org = Organization(name=body.name.strip(), default_currency=body.default_currency)
    db.add(org); db.flush()
    membership = Membership(organization_id=org.id, user_id=user.id, role=MembershipRole.OWNER)
    db.add(membership); _audit(db, org.id, user.id, "organization.created", "organization", org.id); db.commit()
    return _org_read(org, membership.role)


@router.get("/{organization_id}", response_model=OrganizationRead)
def get_organization(organization_id: uuid.UUID, db: DbSession, membership: Membership = ReadRole) -> OrganizationRead:
    return _org_read(db.get(Organization, organization_id), membership.role)


@router.patch("/{organization_id}", response_model=OrganizationRead)
def update_organization(organization_id: uuid.UUID, body: OrganizationUpdate, db: DbSession, user: CurrentUser, membership: Membership = AdminRole) -> OrganizationRead:
    org = db.get(Organization, organization_id)
    changes = body.model_dump(exclude_unset=True)
    if changes.get("default_currency") and changes["default_currency"] != org.default_currency:
        has_transactions = db.scalar(select(Transaction.id).where(Transaction.organization_id == organization_id).limit(1))
        if has_transactions:
            raise HTTPException(status_code=409, detail="Organization currency cannot change after transactions are recorded")
    for key, value in changes.items():
        if value is not None:
            setattr(org, key, value.strip() if key == "name" else value)
    _audit(db, organization_id, user.id, "organization.updated", "organization", organization_id, changes)
    db.commit(); db.refresh(org)
    return _org_read(org, membership.role)


@router.get("/{organization_id}/members", response_model=list[MemberRead])
def list_members(organization_id: uuid.UUID, db: DbSession, membership: Membership = ReadRole) -> list[MemberRead]:
    del membership
    rows = db.execute(select(Membership, User).join(User, User.id == Membership.user_id).where(Membership.organization_id == organization_id).order_by(User.name, User.email)).all()
    return [MemberRead(user_id=u.id, name=u.name, email=u.email, role=m.role.value) for m, u in rows]


@router.post("/{organization_id}/members/invitations", response_model=InvitationRead, status_code=status.HTTP_201_CREATED)
def invite_member(organization_id: uuid.UUID, body: InvitationCreate, db: DbSession, user: CurrentUser, membership: Membership = AdminRole) -> InvitationRead:
    email = str(body.email).strip().lower()
    existing_user = db.scalar(select(User).where(User.email == email))
    if existing_user and db.scalar(select(Membership.id).where(Membership.organization_id == organization_id, Membership.user_id == existing_user.id)):
        raise HTTPException(status_code=409, detail="This user is already a member")
    if membership.role == MembershipRole.ADMIN and body.role == "admin":
        raise HTTPException(status_code=403, detail="Only an owner can invite an admin")
    invitation = db.scalar(select(Invitation).where(Invitation.organization_id == organization_id, Invitation.email == email))
    now = datetime.now(UTC)
    if invitation and invitation.accepted_at:
        raise HTTPException(status_code=409, detail="This invitation has already been accepted")
    if invitation:
        expiry = invitation.expires_at.replace(tzinfo=UTC) if invitation.expires_at.tzinfo is None else invitation.expires_at
        if expiry > now:
            raise HTTPException(status_code=409, detail="A current invitation already exists for this email")
    token = secrets.token_urlsafe(48); expires = now + timedelta(days=7)
    if invitation is None:
        invitation = Invitation(organization_id=organization_id, email=email, role=MembershipRole(body.role), invited_by_id=user.id, token_hash=hash_refresh_token(token), expires_at=expires)
        db.add(invitation)
    else:
        invitation.role = MembershipRole(body.role); invitation.invited_by_id = user.id
        invitation.token_hash = hash_refresh_token(token); invitation.expires_at = expires
    org = db.get(Organization, organization_id)
    link = f"{get_settings().frontend_url.rstrip('/')}/accept-invitation?token={token}"
    try:
        db.flush()
        send_email(email, f"Join {org.name} on RetainAI", f"You were invited to {org.name} as {body.role}.\n\nAccept within 7 days:\n{link}")
        _audit(db, organization_id, user.id, "member.invited", "invitation", invitation.id, {"role": body.role})
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(status_code=503, detail="Invitation email could not be sent; check SMTP configuration") from None
    return InvitationRead(id=invitation.id, email=invitation.email, role=invitation.role.value, expires_at=invitation.expires_at)


@router.post("/{organization_id}/members/invitations/accept", response_model=OrganizationRead)
def accept_existing_invitation(organization_id: uuid.UUID, body: InvitationJoin, db: DbSession, user: CurrentUser) -> OrganizationRead:
    now = datetime.now(UTC)
    invitation = db.scalar(select(Invitation).where(Invitation.organization_id == organization_id, Invitation.token_hash == hash_refresh_token(body.token)))
    if invitation is None or invitation.accepted_at:
        raise HTTPException(status_code=400, detail="Invitation is invalid or already accepted")
    expiry = invitation.expires_at.replace(tzinfo=UTC) if invitation.expires_at.tzinfo is None else invitation.expires_at
    if expiry <= now or invitation.email != user.email:
        raise HTTPException(status_code=400, detail="Invitation is invalid, expired, or addressed to another user")
    if db.scalar(select(Membership.id).where(Membership.organization_id == organization_id, Membership.user_id == user.id)):
        raise HTTPException(status_code=409, detail="You are already a member")
    member = Membership(organization_id=organization_id, user_id=user.id, role=invitation.role)
    invitation.accepted_at = now; db.add(member)
    _audit(db, organization_id, user.id, "member.joined", "membership", member.id)
    db.commit()
    return _org_read(db.get(Organization, organization_id), member.role)


@router.patch("/{organization_id}/members/{member_user_id}", response_model=MemberRead)
def update_member_role(organization_id: uuid.UUID, member_user_id: uuid.UUID, body: MemberRoleUpdate, db: DbSession, user: CurrentUser, membership: Membership = OwnerRole) -> MemberRead:
    del membership
    role = body.role
    if role not in {"admin", "analyst", "viewer"}:
        raise HTTPException(status_code=422, detail="Role must be admin, analyst, or viewer")
    target = db.scalar(select(Membership).where(Membership.organization_id == organization_id, Membership.user_id == member_user_id))
    if target is None:
        raise HTTPException(status_code=404, detail="Member not found")
    if target.role == MembershipRole.OWNER:
        raise HTTPException(status_code=409, detail="Owner role cannot be changed here")
    target.role = MembershipRole(role); target_user = db.get(User, member_user_id)
    _audit(db, organization_id, user.id, "member.role_changed", "membership", target.id, {"role": role})
    db.commit()
    return MemberRead(user_id=target_user.id, name=target_user.name, email=target_user.email, role=target.role.value)


@router.delete("/{organization_id}/members/{member_user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(organization_id: uuid.UUID, member_user_id: uuid.UUID, db: DbSession, user: CurrentUser, membership: Membership = AdminRole) -> None:
    target = db.scalar(select(Membership).where(Membership.organization_id == organization_id, Membership.user_id == member_user_id))
    if target is None:
        raise HTTPException(status_code=404, detail="Member not found")
    if target.role == MembershipRole.OWNER:
        raise HTTPException(status_code=409, detail="Owner membership cannot be removed here")
    if membership.role == MembershipRole.ADMIN and target.role == MembershipRole.ADMIN:
        raise HTTPException(status_code=403, detail="An admin cannot remove another admin")
    _audit(db, organization_id, user.id, "member.removed", "membership", target.id)
    db.delete(target); db.commit()


@router.get("/{organization_id}/audit-logs")
def list_audit_logs(organization_id: uuid.UUID, db: DbSession, membership: Membership = AdminRole, limit: int = Query(default=100, ge=1, le=200), offset: int = Query(default=0, ge=0)) -> list[dict]:
    del membership
    rows = db.scalars(select(AuditLog).where(AuditLog.organization_id == organization_id).order_by(AuditLog.created_at.desc()).limit(limit).offset(offset)).all()
    return [{"id": r.id, "actor_user_id": r.actor_user_id, "action": r.action, "target_type": r.target_type, "target_id": r.target_id, "metadata": r.safe_metadata, "created_at": r.created_at} for r in rows]
