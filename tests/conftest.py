"""Fixtures for tests that need a real Postgres (the isolation tests).

These tests need the test database to exist and be migrated (see README). If the URLs are
not configured they are skipped, so the rest of the suite still runs anywhere.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pairavi.common.config import get_settings
from pairavi.common.db import make_engine, make_sessionmaker, platform_session, tenant_session


@dataclass
class Seeded:
    tenant_id: UUID
    canary: str


@pytest.fixture
async def maker() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Session factory connected as pairavi_app (the role RLS applies to)."""
    s = get_settings()
    if not (s.test_database_url and s.test_migration_url):
        pytest.skip("PAIRAVI_TEST_DATABASE_URL / PAIRAVI_TEST_MIGRATION_URL not set")

    # Start every test from empty tables. Done as the owner role.
    owner = make_engine(s.test_migration_url, null_pool=True)
    async with owner.begin() as conn:
        await conn.execute(
            text("TRUNCATE tenant, app_user, entitlement, usage_event, audit_event CASCADE")
        )
    await owner.dispose()

    engine = make_engine(s.test_database_url, null_pool=True)
    yield make_sessionmaker(engine)
    await engine.dispose()


async def seed_tenant(maker: async_sessionmaker[AsyncSession], label: str) -> Seeded:
    """Create a tenant with one row in every tenant-owned table, each carrying a canary."""
    canary = f"CANARY-{label}-7f3a9c"
    async with platform_session(maker) as s:
        tid = (
            await s.execute(
                text(
                    "INSERT INTO tenant (name, state, district) "
                    "VALUES (:n, 'MP', 'Indore') RETURNING id"
                ),
                {"n": f"Chamber {canary}"},
            )
        ).scalar_one()
        await s.execute(text("INSERT INTO entitlement (tenant_id) VALUES (:t)"), {"t": tid})
    async with tenant_session(maker, tid) as s:
        await s.execute(
            text(
                "INSERT INTO app_user (tenant_id, email, full_name, role) "
                "VALUES (:t, :e, :n, 'advocate')"
            ),
            {"t": tid, "e": f"{label.lower()}@example.test", "n": f"Adv {canary}"},
        )
        await s.execute(
            text(
                "INSERT INTO usage_event (tenant_id, kind, quantity, ref) "
                "VALUES (:t, 'dictation_seconds', 60, :r)"
            ),
            {"t": tid, "r": canary},
        )
        await s.execute(
            text(
                "INSERT INTO audit_event (tenant_id, action, detail) "
                "VALUES (:t, 'seed', CAST(:d AS jsonb))"
            ),
            {"t": tid, "d": f'{{"note": "{canary}"}}'},
        )
    return Seeded(tenant_id=tid, canary=canary)
