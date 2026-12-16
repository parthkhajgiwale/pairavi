"""entitlement service: issues signed claims; the billing system updates subscriptions."""

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException

from pairavi.common.config import get_settings
from pairavi.common.deps import IdentityCtx, PlatformUser
from pairavi.common.entitlement import ACTIVE_STATUSES, effective_status, issue_claim
from pairavi.tenancy import repo
from pairavi.tenancy.schemas import ClaimOut, EntitlementOut, EntitlementUpdate

router = APIRouter(prefix="/v1")


@router.post("/entitlement/claim", response_model=ClaimOut)
async def get_claim(ctx: IdentityCtx) -> ClaimOut:
    """Exchange a sign-in for a 15-minute entitlement claim. Clients refresh it before expiry."""
    settings = get_settings()
    async with ctx.tx() as s:
        ent = await repo.get_entitlement(s, ctx.principal.tenant_id)
    if ent is None:
        raise HTTPException(403, "no subscription found for this chamber")
    now = datetime.now(UTC)
    status = effective_status(ent["status"], ent["grace_ends_at"], now)
    if status not in ACTIVE_STATUSES:
        raise HTTPException(403, f"subscription is {status}")
    return ClaimOut(
        claim=issue_claim(ent, now, settings),
        status=status,
        expires_in=settings.entitlement_claim_ttl_seconds,
    )


@router.put("/platform/entitlements/{tenant_id}", response_model=EntitlementOut)
async def update_entitlement(
    tenant_id: UUID, body: EntitlementUpdate, ctx: PlatformUser
) -> EntitlementOut:
    """Called by Tanat's billing system (or staff) when a subscription starts, renews,
    changes plan or lapses. Suspend / reactivate / close a tenant by setting `status`."""
    changes = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    async with ctx.tx(acting_for=tenant_id) as s:
        row = await repo.update_entitlement(s, tenant_id, changes, get_settings().grace_period_days)
        if row is None:
            raise HTTPException(404, "tenant not found")
        await ctx.audit(
            s, tenant_id, "entitlement.updated", "entitlement", str(tenant_id),
            {"fields": sorted(changes), "status": row["status"]},
        )  # fmt: skip
    return EntitlementOut(**row)
