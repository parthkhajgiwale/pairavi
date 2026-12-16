"""FastAPI dependencies: who is calling, what they may do, and whether the tenant has paid.

Order of checks for a chamber request:
  1. valid sign-in token                          -> else 401
  2. tenant has an active entitlement claim       -> else 403 (the "gateway" check)
  3. the user has an active account in that chamber, role read from the DATABASE on every
     request, so a permission change or deactivation applies at once (BRD s.4)
  4. the role holds the capability the route needs -> else 403
"""

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pairavi.common.config import Settings, get_settings
from pairavi.common.db import platform_session, scope_to_tenant, tenant_session
from pairavi.common.entitlement import verify_claim
from pairavi.common.middleware import request_id_ctx
from pairavi.common.permissions import can
from pairavi.common.tokens import TokenError, read_key, verify
from pairavi.tenancy import repo

Maker = async_sessionmaker[AsyncSession]


@dataclass(frozen=True)
class Principal:
    subject: str
    user_id: UUID
    tenant_id: UUID
    role: str
    email: str


@dataclass(frozen=True)
class Ctx:
    """A signed-in chamber user. Use ctx.tx() for each unit of work."""

    principal: Principal
    maker: Maker
    request_id: str

    def tx(self) -> AbstractAsyncContextManager[AsyncSession]:
        return tenant_session(self.maker, self.principal.tenant_id)

    async def audit(
        self,
        s: AsyncSession,
        action: str,
        entity: str | None = None,
        entity_id: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        await repo.write_audit(
            s,
            self.principal.tenant_id,
            actor_user_id=self.principal.user_id,
            actor_label=None,
            action=action,
            entity=entity,
            entity_id=entity_id,
            request_id=self.request_id,
            detail=detail,
        )


@dataclass(frozen=True)
class PlatformCtx:
    """Tanat staff (platform_admin). No access to chamber content (FR-PLT-06)."""

    subject: str
    maker: Maker
    request_id: str

    @asynccontextmanager
    async def tx(self, acting_for: UUID | None = None) -> AsyncIterator[AsyncSession]:
        async with platform_session(self.maker) as s:
            if acting_for is not None:
                await scope_to_tenant(s, acting_for)
            yield s

    async def audit(
        self,
        s: AsyncSession,
        tenant_id: UUID,
        action: str,
        entity: str | None = None,
        entity_id: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        """Call inside tx(acting_for=tenant_id). Visible to that chamber's admin (NFR-11)."""
        await repo.write_audit(
            s,
            tenant_id,
            actor_user_id=None,
            actor_label=f"platform:{self.subject}",
            action=action,
            entity=entity,
            entity_id=entity_id,
            request_id=self.request_id,
            detail=detail,
        )


def get_maker(request: Request) -> Maker:
    maker: Maker | None = getattr(request.app.state, "sessionmaker", None)
    if maker is None:
        raise HTTPException(503, "database is not configured")
    return maker


def _claims(request: Request, settings: Settings) -> dict[str, Any]:
    auth = request.headers.get("authorization", "")
    scheme, _, token = auth.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "missing bearer token", headers={"WWW-Authenticate": "Bearer"})
    try:
        return verify(
            token,
            read_key(settings.auth_public_key_file),
            issuer=settings.auth_issuer,
            audience=settings.auth_audience,
            algorithm=settings.auth_algorithm,
        )
    except TokenError:
        raise HTTPException(
            401, "invalid or expired token", headers={"WWW-Authenticate": "Bearer"}
        ) from None


async def _chamber_ctx(
    request: Request, maker: Maker, settings: Settings, entitlement_claim: str | None, *, paid: bool
) -> Ctx:
    claims = _claims(request, settings)
    if claims.get("role") == "platform_admin":
        raise HTTPException(403, "platform accounts cannot use chamber routes")
    try:
        tenant_id = UUID(str(claims.get("tenant_id")))
    except ValueError:
        raise HTTPException(401, "token has no tenant") from None

    if paid:
        if not entitlement_claim:
            raise HTTPException(403, "subscription_required: send X-Entitlement-Claim")
        try:
            verify_claim(entitlement_claim, settings, tenant_id=tenant_id)
        except TokenError as exc:
            raise HTTPException(403, f"subscription_required: {exc}") from None

    async with tenant_session(maker, tenant_id) as s:
        user = await repo.resolve_user(
            s, str(claims["sub"]), claims.get("email"), bool(claims.get("email_verified"))
        )
    if user is None or not user["is_active"]:
        raise HTTPException(403, "no active account in this chamber")
    return Ctx(
        principal=Principal(
            subject=str(claims["sub"]),
            user_id=user["id"],
            tenant_id=tenant_id,
            role=user["role"],
            email=user["email"],
        ),
        maker=maker,
        request_id=request_id_ctx.get(),
    )


async def chamber_ctx(
    request: Request,
    maker: Annotated[Maker, Depends(get_maker)],
    x_entitlement_claim: Annotated[str | None, Header()] = None,
) -> Ctx:
    """Signed in, with an active subscription claim."""
    return await _chamber_ctx(request, maker, get_settings(), x_entitlement_claim, paid=True)


async def identity_ctx(request: Request, maker: Annotated[Maker, Depends(get_maker)]) -> Ctx:
    """Signed in, no claim needed. Only for obtaining a claim."""
    return await _chamber_ctx(request, maker, get_settings(), None, paid=False)


async def platform_ctx(
    request: Request, maker: Annotated[Maker, Depends(get_maker)]
) -> PlatformCtx:
    claims = _claims(request, get_settings())
    if claims.get("role") != "platform_admin":
        raise HTTPException(403, "platform administrators only")
    return PlatformCtx(subject=str(claims["sub"]), maker=maker, request_id=request_id_ctx.get())


def require(capability: str) -> Callable[[Ctx], Ctx]:
    """Dependency factory: the signed-in user's role must hold this capability."""

    def check(ctx: Annotated[Ctx, Depends(chamber_ctx)]) -> Ctx:
        if not can(ctx.principal.role, capability):
            raise HTTPException(403, f"your role cannot do this ({capability})")
        return ctx

    return check


ChamberCtx = Annotated[Ctx, Depends(chamber_ctx)]
IdentityCtx = Annotated[Ctx, Depends(identity_ctx)]
PlatformUser = Annotated[PlatformCtx, Depends(platform_ctx)]
