from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
    ),
]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Role = Literal["chamber_admin", "advocate", "clerk", "typist", "client"]
Status = Literal["trial", "active", "grace", "suspended", "closed"]


class TenantCreate(BaseModel):
    name: Name
    state: Name
    district: Name
    admin_email: Email
    admin_name: Name


class TenantOut(BaseModel):
    id: UUID
    name: str
    state: str
    district: str
    created_at: datetime
    status: str | None
    plan: str | None
    max_users: int | None


class TenantCreated(BaseModel):
    tenant_id: UUID
    admin_user_id: UUID


class UserCreate(BaseModel):
    email: Email
    full_name: Name
    role: Role


class UserUpdate(BaseModel):
    role: Role | None = None
    is_active: bool | None = None


class UserOut(BaseModel):
    id: UUID
    email: str
    full_name: str
    role: str
    is_active: bool


class MeOut(BaseModel):
    user: UserOut
    tenant_name: str
    capabilities: list[str]


class AuditOut(BaseModel):
    id: int
    actor_user_id: UUID | None
    actor_label: str | None
    action: str
    entity: str | None
    entity_id: str | None
    request_id: str | None
    detail: dict[str, Any]
    occurred_at: datetime


class UsageSummary(BaseModel):
    period_start: datetime
    usage: dict[str, float]
    dictation_hours_used: float
    limits: dict[str, int]


class EntitlementUpdate(BaseModel):
    status: Status | None = None
    plan: Name | None = None
    max_users: int | None = Field(default=None, ge=1)
    max_dictation_hours: int | None = Field(default=None, ge=0)
    max_storage_gb: int | None = Field(default=None, ge=0)
    languages: list[str] | None = None
    features: dict[str, Any] | None = None
    grace_ends_at: datetime | None = None


class EntitlementOut(BaseModel):
    tenant_id: UUID
    status: str
    plan: str
    max_users: int
    max_dictation_hours: int
    max_storage_gb: int
    languages: list[str]
    features: dict[str, Any]
    grace_ends_at: datetime | None


class ClaimOut(BaseModel):
    claim: str
    status: str
    expires_in: int
