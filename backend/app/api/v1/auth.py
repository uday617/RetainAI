from datetime import UTC, datetime, timedelta
import secrets

from fastapi import APIRouter, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, DbSession
from app.core.config import get_settings
from app.core.security import (
    create_access_token,
    create_refresh_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from app.models.auth import AuditLog, AuthSession, Invitation, Membership, MembershipRole, Organization, PasswordReset, User
from app.schemas.auth import (
    AuthResponse, InvitationAccept, LoginRequest, OrganizationRead, PasswordResetConfirm,
    PasswordResetRequest, RegisterRequest, TokenPair, ProfileUpdate, PasswordChange,
)
from app.services.email import email_is_configured, send_email
from app.services.rate_limit import rate_limiter

router = APIRouter(prefix="/auth", tags=["authentication"])


def _set_refresh_cookie(response: Response, refresh_token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key="retainai_refresh",
        value=refresh_token,
        httponly=True,
        secure=settings.app_env == "production",
        samesite="lax",
        max_age=settings.refresh_token_days * 24 * 60 * 60,
        path=f"{settings.api_v1_prefix}/auth",
    )


def _is_expired(value: datetime, now: datetime) -> bool:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value <= now


def _auth_payload(user: User, db: Session, response: Response) -> AuthResponse:
    memberships = db.scalars(select(Membership).where(Membership.user_id == user.id)).all()
    organizations = [
        OrganizationRead(
            id=m.organization.id, name=m.organization.name, role=m.role.value,
            default_currency=m.organization.default_currency,
            churn_inactivity_days=m.organization.churn_inactivity_days,
        )
        for m in memberships
    ]
    refresh = create_refresh_token()
    now = datetime.now(UTC)
    db.add(AuthSession(
        user_id=user.id,
        refresh_token_hash=hash_refresh_token(refresh),
        expires_at=now + timedelta(days=get_settings().refresh_token_days),
    ))
    access, expires = create_access_token(user.id)
    db.commit()
    _set_refresh_cookie(response, refresh)
    return AuthResponse(
        access_token=access, access_expires_in=expires,
        user=user, organizations=organizations,
    )


@router.post("/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def register(body: RegisterRequest, db: DbSession, response: Response) -> AuthResponse:
    normalized_email = str(body.email).strip().lower()
    user = User(name=body.name.strip(), email=normalized_email, password_hash=hash_password(body.password))
    organization = Organization(name=body.organization_name.strip())
    db.add_all([user, organization])
    try:
        db.flush()
        db.add(Membership(organization_id=organization.id, user_id=user.id, role=MembershipRole.OWNER))
        db.add(AuditLog(organization_id=organization.id, actor_user_id=user.id, action="organization.created", target_type="organization", target_id=str(organization.id), safe_metadata={"source": "registration"}))
        db.flush()
        return _auth_payload(user, db, response)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists") from None


@router.post("/login", response_model=AuthResponse)
def login(request: Request, body: LoginRequest, db: DbSession, response: Response) -> AuthResponse:
    rate_limiter.enforce(
        request,
        "auth:login",
        ip_limit=30,
        ip_window_seconds=60,
        identity=str(body.email),
        identity_limit=10,
        identity_window_seconds=900,
    )
    user = db.scalar(select(User).where(User.email == str(body.email).strip().lower()))
    if user is None or not user.is_active or not verify_password(body.password, user.password_hash):
        if user is not None:
            for membership in db.scalars(select(Membership).where(Membership.user_id == user.id)).all():
                db.add(AuditLog(organization_id=membership.organization_id, actor_user_id=user.id, action="auth.login_failed", target_type="user", target_id=str(user.id), safe_metadata={}))
            db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Email or password is incorrect")
    for membership in db.scalars(select(Membership).where(Membership.user_id == user.id)).all():
        db.add(AuditLog(organization_id=membership.organization_id, actor_user_id=user.id, action="auth.login_succeeded", target_type="user", target_id=str(user.id), safe_metadata={}))
    return _auth_payload(user, db, response)


@router.post("/refresh", response_model=TokenPair)
def refresh(request: Request, response: Response, db: DbSession) -> TokenPair:
    rate_limiter.enforce(
        request,
        "auth:refresh",
        ip_limit=60,
        ip_window_seconds=60,
    )
    refresh_token = request.cookies.get("retainai_refresh")
    if not refresh_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token is invalid or expired")
    token_hash = hash_refresh_token(refresh_token)
    session = db.scalar(select(AuthSession).where(AuthSession.refresh_token_hash == token_hash))
    now = datetime.now(UTC)
    if session is None or session.revoked_at is not None or _is_expired(session.expires_at, now):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token is invalid or expired")
    user = db.get(User, session.user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Account is inactive")
    session.revoked_at = now
    new_refresh = create_refresh_token()
    db.add(AuthSession(
        user_id=user.id,
        refresh_token_hash=hash_refresh_token(new_refresh),
        expires_at=now + timedelta(days=get_settings().refresh_token_days),
    ))
    access, expires = create_access_token(user.id)
    db.commit()
    _set_refresh_cookie(response, new_refresh)
    return TokenPair(access_token=access, access_expires_in=expires)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, response: Response, db: DbSession, user: CurrentUser) -> None:
    refresh_token = request.cookies.get("retainai_refresh")
    session = db.scalar(select(AuthSession).where(AuthSession.refresh_token_hash == hash_refresh_token(refresh_token))) if refresh_token else None
    if session is not None and session.user_id == user.id and session.revoked_at is None:
        session.revoked_at = datetime.now(UTC)
    for membership in db.scalars(select(Membership).where(Membership.user_id == user.id)).all():
        db.add(AuditLog(organization_id=membership.organization_id, actor_user_id=user.id, action="auth.logout", target_type="user", target_id=str(user.id), safe_metadata={}))
    db.commit()
    response.delete_cookie(key="retainai_refresh", path=f"{get_settings().api_v1_prefix}/auth")
    return None


@router.get("/me")
def me(db: DbSession, user: CurrentUser) -> dict[str, object]:
    memberships = db.scalars(select(Membership).where(Membership.user_id == user.id)).all()
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "organizations": [
            {"id": m.organization.id, "name": m.organization.name, "role": m.role.value}
            for m in memberships
        ],
    }


@router.patch("/me")
def update_profile(body: ProfileUpdate, db: DbSession, user: CurrentUser) -> dict[str, object]:
    user.name = body.name.strip()
    for membership in db.scalars(select(Membership).where(Membership.user_id == user.id)).all():
        db.add(AuditLog(organization_id=membership.organization_id, actor_user_id=user.id, action="profile.updated", target_type="user", target_id=str(user.id), safe_metadata={"fields": ["name"]}))
    db.commit()
    db.refresh(user)
    return {"id": user.id, "name": user.name, "email": user.email}


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(body: PasswordChange, db: DbSession, user: CurrentUser) -> None:
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    user.password_hash = hash_password(body.new_password)
    now = datetime.now(UTC)
    sessions = db.scalars(select(AuthSession).where(AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None))).all()
    for session in sessions:
        session.revoked_at = now
    for membership in db.scalars(select(Membership).where(Membership.user_id == user.id)).all():
        db.add(AuditLog(organization_id=membership.organization_id, actor_user_id=user.id, action="security.password_changed", target_type="user", target_id=str(user.id), safe_metadata={}))
    db.commit()


@router.post("/forgot-password", status_code=status.HTTP_202_ACCEPTED)
def forgot_password(request: Request, body: PasswordResetRequest, db: DbSession) -> dict[str, str]:
    rate_limiter.enforce(
        request,
        "auth:forgot-password",
        ip_limit=30,
        ip_window_seconds=60,
        identity=str(body.email),
        identity_limit=3,
        identity_window_seconds=3600,
    )
    if not email_is_configured():
        raise HTTPException(status_code=503, detail="Password reset email is not configured")
    user = db.scalar(select(User).where(User.email == str(body.email).strip().lower(), User.is_active.is_(True)))
    if user is not None:
        token = secrets.token_urlsafe(48)
        now = datetime.now(UTC)
        db.add(PasswordReset(user_id=user.id, token_hash=hash_refresh_token(token), expires_at=now + timedelta(minutes=30)))
        try:
            db.flush()
            link = f"{get_settings().frontend_url.rstrip('/')}/reset-password?token={token}"
            send_email(user.email, "Reset your RetainAI password", f"Use this one-time link within 30 minutes:\n\n{link}\n\nIf you did not request this, ignore this message.")
            db.commit()
        except Exception:
            db.rollback()
            raise HTTPException(status_code=502, detail="Password reset email could not be sent") from None
    return {"message": "If the account exists, password reset instructions will be sent."}


@router.post("/reset-password", status_code=status.HTTP_204_NO_CONTENT)
def reset_password(request: Request, body: PasswordResetConfirm, db: DbSession) -> None:
    rate_limiter.enforce(
        request,
        "auth:reset-password",
        ip_limit=30,
        ip_window_seconds=60,
    )
    now = datetime.now(UTC)
    reset = db.scalar(select(PasswordReset).where(PasswordReset.token_hash == hash_refresh_token(body.token)))
    if reset is None or reset.consumed_at is not None or _is_expired(reset.expires_at, now):
        raise HTTPException(status_code=400, detail="Reset link is invalid or expired")
    user = db.get(User, reset.user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=400, detail="Reset link is invalid or expired")
    user.password_hash = hash_password(body.password)
    reset.consumed_at = now
    db.query(AuthSession).filter(AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None)).update({AuthSession.revoked_at: now})
    db.query(PasswordReset).filter(PasswordReset.user_id == user.id, PasswordReset.consumed_at.is_(None)).update({PasswordReset.consumed_at: now})
    db.commit()


@router.post("/invitations/accept", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def accept_invitation(request: Request, body: InvitationAccept, response: Response, db: DbSession) -> AuthResponse:
    rate_limiter.enforce(
        request,
        "auth:invitation-accept",
        ip_limit=30,
        ip_window_seconds=60,
    )
    now = datetime.now(UTC)
    invitation = db.scalar(select(Invitation).where(Invitation.token_hash == hash_refresh_token(body.token)))
    if invitation is None or invitation.accepted_at is not None or _is_expired(invitation.expires_at, now):
        raise HTTPException(status_code=400, detail="Invitation is invalid or expired")
    if db.scalar(select(User.id).where(User.email == invitation.email)) is not None:
        raise HTTPException(status_code=409, detail="This email already has an account. Sign in and accept the invitation from your organization.")
    user = User(name=body.name.strip(), email=invitation.email, password_hash=hash_password(body.password))
    db.add(user)
    try:
        db.flush()
        db.add(Membership(organization_id=invitation.organization_id, user_id=user.id, role=invitation.role))
        invitation.accepted_at = now
        db.flush()
        return _auth_payload(user, db, response)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Invitation could not be accepted") from None
