import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints
from typing import Annotated, Literal


Password = Annotated[str, StringConstraints(min_length=12, max_length=128)]


class RegisterRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    password: Password
    organization_name: str = Field(min_length=2, max_length=160)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    email: EmailStr


class OrganizationRead(BaseModel):
    id: uuid.UUID
    name: str
    role: str
    default_currency: str = "USD"
    churn_inactivity_days: int = 90


class TokenPair(BaseModel):
    access_token: str
    token_type: str = "bearer"
    access_expires_in: int


class AuthResponse(TokenPair):
    user: UserRead
    organizations: list[OrganizationRead]


class CurrentUserRead(UserRead):
    organizations: list[OrganizationRead]


class ProfileUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: Password


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    default_currency: str = Field(default="USD", min_length=3, max_length=3, pattern="^[A-Z]{3}$")


class OrganizationUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    default_currency: str | None = Field(default=None, min_length=3, max_length=3, pattern="^[A-Z]{3}$")
    churn_inactivity_days: int | None = Field(default=None, ge=30, le=365)


class InvitationCreate(BaseModel):
    email: EmailStr
    role: Literal["admin", "analyst", "viewer"]


class InvitationAccept(BaseModel):
    token: str = Field(min_length=40, max_length=200)
    name: str = Field(min_length=1, max_length=120)
    password: Password


class InvitationJoin(BaseModel):
    token: str = Field(min_length=40, max_length=200)


class InvitationRead(BaseModel):
    id: uuid.UUID
    email: EmailStr
    role: str
    expires_at: datetime


class PasswordResetRequest(BaseModel):
    email: EmailStr


class PasswordResetConfirm(BaseModel):
    token: str = Field(min_length=40, max_length=200)
    password: Password


class MemberRead(BaseModel):
    user_id: uuid.UUID
    name: str
    email: EmailStr
    role: str


class MemberRoleUpdate(BaseModel):
    role: Literal["admin", "analyst", "viewer"]
