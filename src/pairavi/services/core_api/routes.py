"""core-api: tenants (platform), users, audit log and usage for a chamber."""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import IntegrityError

from pairavi.common.db import scope_to_tenant
from pairavi.common.deps import ChamberCtx, Ctx, PlatformUser, require
from pairavi.common.permissions import capabilities_for
from pairavi.tenancy import repo
from pairavi.tenancy.schemas import (
    AuditOut,
    MeOut,
    TenantCreate,
    TenantCreated,
    TenantOut,
    UsageSummary,
    UserCreate,
    UserOut,
    UserUpdate,
)

router = APIRouter(prefix="/v1")

UserAdmin = Annotated[Ctx, Depends(require("manage_users"))]
AuditViewer = Annotated[Ctx, Depends(require("audit_view"))]
UsageViewer = Annotated[Ctx, Depends(require("usage_view"))]


# --- Tanat platform: tenants (FR-ONB-01) ---------------------------------------------------


@router.post("/platform/tenants", status_code=201, response_model=TenantCreated)
async def create_tenant(body: TenantCreate, ctx: PlatformUser) -> TenantCreated:
    async with ctx.tx() as s:
        tenant_id = await repo.create_tenant(s, body.name, body.state, body.district)
        admin = await repo.create_user(
            s, tenant_id, body.admin_email, body.admin_name, "chamber_admin"
        )
        # write this chamber's audit trail in the same transaction
        await scope_to_tenant(s, tenant_id)
        await ctx.audit(
            s, tenant_id, "tenant.created", "tenant", str(tenant_id),
            {"admin_user_id": str(admin["id"])},
        )  # fmt: skip
    return TenantCreated(tenant_id=tenant_id, admin_user_id=admin["id"])


@router.get("/platform/tenants", response_model=list[TenantOut])
async def list_tenants(ctx: PlatformUser) -> list[TenantOut]:
    async with ctx.tx() as s:
        return [TenantOut(**t) for t in await repo.list_tenants(s)]


# --- Chamber: who am I ---------------------------------------------------------------------


@router.get("/me", response_model=MeOut)
async def me(ctx: ChamberCtx) -> MeOut:
    async with ctx.tx() as s:
        user = await repo.get_user(s, ctx.principal.user_id)
        tenant = await repo.get_tenant(s)
    if user is None or tenant is None:
        raise HTTPException(404, "account not found")
    return MeOut(
        user=UserOut(**user),
        tenant_name=tenant["name"],
        capabilities=capabilities_for(ctx.principal.role),
    )


# --- Chamber: users (FR-ADM-01) --------------------------------------------------------------


@router.get("/users", response_model=list[UserOut])
async def list_users(ctx: UserAdmin) -> list[UserOut]:
    async with ctx.tx() as s:
        return [UserOut(**u) for u in await repo.list_users(s)]


@router.post("/users", status_code=201, response_model=UserOut)
async def create_user(body: UserCreate, ctx: UserAdmin) -> UserOut:
    try:
        async with ctx.tx() as s:
            ent = await repo.get_entitlement(s, ctx.principal.tenant_id)
            if ent is None or await repo.count_active_users(s) >= ent["max_users"]:
                raise HTTPException(409, "user limit for the plan has been reached")
            user = await repo.create_user(
                s, ctx.principal.tenant_id, body.email, body.full_name, body.role
            )
            await ctx.audit(s, "user.created", "user", str(user["id"]), {"role": body.role})
    except IntegrityError:
        raise HTTPException(409, "a user with this e-mail already exists") from None
    return UserOut(**user)


@router.patch("/users/{user_id}", response_model=UserOut)
async def update_user(user_id: UUID, body: UserUpdate, ctx: UserAdmin) -> UserOut:
    async with ctx.tx() as s:
        target = await repo.get_user(s, user_id)
        if target is None:
            raise HTTPException(404, "user not found")
        stays_admin = (body.role or target["role"]) == "chamber_admin" and (
            target["is_active"] if body.is_active is None else body.is_active
        )
        was_admin = target["role"] == "chamber_admin" and target["is_active"]
        if was_admin and not stays_admin and await repo.count_active_admins(s) <= 1:
            raise HTTPException(409, "a chamber must keep at least one active administrator")
        user = await repo.update_user(s, user_id, body.role, body.is_active)
        if user is None:
            raise HTTPException(404, "user not found")
        await ctx.audit(
            s, "user.updated", "user", str(user_id),
            {"role": body.role, "is_active": body.is_active},
        )  # fmt: skip
    return UserOut(**user)


# --- Chamber: audit log (FR-ADM-05) and usage (FR-PLT-03) ------------------------------------


@router.get("/audit", response_model=list[AuditOut])
async def audit_log(
    ctx: AuditViewer, limit: Annotated[int, Query(ge=1, le=500)] = 50
) -> list[AuditOut]:
    async with ctx.tx() as s:
        return [AuditOut(**e) for e in await repo.list_audit(s, limit)]


@router.get("/usage/summary", response_model=UsageSummary)
async def usage_summary(ctx: UsageViewer) -> UsageSummary:
    start = repo.month_start(datetime.now(UTC))
    async with ctx.tx() as s:
        ent = await repo.get_entitlement(s, ctx.principal.tenant_id)
        totals = await repo.usage_totals(s, start)
    if ent is None:
        raise HTTPException(403, "no subscription found for this chamber")
    return UsageSummary(
        period_start=start,
        usage=totals,
        dictation_hours_used=round(totals.get("dictation_seconds", 0.0) / 3600, 3),
        limits={
            "max_users": ent["max_users"],
            "max_dictation_hours": ent["max_dictation_hours"],
            "max_storage_gb": ent["max_storage_gb"],
        },
    )
