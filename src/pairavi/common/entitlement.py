"""Entitlement claims: a short-lived signed statement of a tenant's subscription.

Issued only by the entitlement service. Verified by the gateway and by every model server,
so no internal route can skip the subscription check (Architecture s.2, principle 2).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from pairavi.common.config import Settings
from pairavi.common.tokens import TokenError, read_key, sign, verify

ACTIVE_STATUSES = frozenset({"trial", "active", "grace"})
CLAIM_ISSUER = "pairavi-entitlement"
CLAIM_AUDIENCE = "pairavi"


@dataclass(frozen=True)
class Claim:
    tenant_id: UUID
    status: str
    plan: str
    limits: dict[str, int]
    languages: list[str]
    features: dict[str, Any]


def effective_status(status: str, grace_ends_at: datetime | None, now: datetime) -> str:
    """A tenant in grace whose grace period has ended is suspended."""
    if status == "grace" and grace_ends_at is not None and now > grace_ends_at:
        return "suspended"
    return status


def issue_claim(ent: Mapping[str, Any], now: datetime, settings: Settings) -> str:
    status = effective_status(ent["status"], ent.get("grace_ends_at"), now)
    claims = {
        "sub": str(ent["tenant_id"]),
        "typ": "entitlement",
        "tenant_id": str(ent["tenant_id"]),
        "status": status,
        "plan": ent["plan"],
        "limits": {
            "max_users": ent["max_users"],
            "max_dictation_hours": ent["max_dictation_hours"],
            "max_storage_gb": ent["max_storage_gb"],
        },
        "languages": list(ent["languages"]),
        "features": dict(ent["features"]),
    }
    return sign(
        claims,
        read_key(settings.entitlement_private_key_file),
        issuer=CLAIM_ISSUER,
        audience=CLAIM_AUDIENCE,
        ttl_seconds=settings.entitlement_claim_ttl_seconds,
    )


def verify_claim(token: str, settings: Settings, *, tenant_id: UUID | None = None) -> Claim:
    """Raises TokenError unless the claim is genuine, unexpired, active and (optionally)
    for the expected tenant. Model servers call this before running anything."""
    data = verify(
        token,
        read_key(settings.entitlement_public_key_file),
        issuer=CLAIM_ISSUER,
        audience=CLAIM_AUDIENCE,
    )
    if data.get("typ") != "entitlement":
        raise TokenError("not an entitlement claim")
    claim = Claim(
        tenant_id=UUID(data["tenant_id"]),
        status=data["status"],
        plan=data["plan"],
        limits=data["limits"],
        languages=data["languages"],
        features=data["features"],
    )
    if claim.status not in ACTIVE_STATUSES:
        raise TokenError("subscription is not active")
    if tenant_id is not None and claim.tenant_id != tenant_id:
        raise TokenError("claim belongs to a different tenant")
    return claim
