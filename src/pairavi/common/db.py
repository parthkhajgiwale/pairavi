"""Database access with tenant isolation.

Every request that touches tenant data must go through tenant_session(), which sets the
Postgres session variable that the row-level-security policies read. Without it, queries
return no rows (fail closed).
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool


def make_engine(url: str, *, null_pool: bool = False) -> AsyncEngine:
    if null_pool:
        return create_async_engine(url, poolclass=NullPool)
    return create_async_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5)


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


@asynccontextmanager
async def tenant_session(
    maker: async_sessionmaker[AsyncSession], tenant_id: UUID
) -> AsyncIterator[AsyncSession]:
    """One transaction scoped to a single tenant. Commits on success, rolls back on error.

    set_config(..., true) is transaction-local, so the tenant id can never leak to the next
    user of a pooled connection.
    """
    async with maker() as session, session.begin():
        await session.execute(
            text("SELECT set_config('app.tenant_id', :tid, true)"), {"tid": str(tenant_id)}
        )
        yield session


@asynccontextmanager
async def platform_session(
    maker: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """For Tanat platform operations only (create tenants, entitlement, metering reports).

    Never open this from a request made by a chamber user.
    """
    async with maker() as session, session.begin():
        await session.execute(text("SELECT set_config('app.platform', 'on', true)"))
        yield session


async def scope_to_tenant(session: AsyncSession, tenant_id: UUID) -> None:
    """Inside a platform transaction, also act as one tenant (e.g. to write its audit trail)."""
    await session.execute(
        text("SELECT set_config('app.tenant_id', :tid, true)"), {"tid": str(tenant_id)}
    )


async def check_database(url: str) -> bool:
    engine = make_engine(url, null_pool=True)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False
    finally:
        await engine.dispose()
