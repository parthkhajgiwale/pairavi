"""Fixtures for tests that need a real Postgres (the isolation tests).

These tests need the test database to exist and be migrated (see README). If the URLs are
not configured they are skipped, so the rest of the suite still runs anywhere.
"""

from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pairavi.common.app_factory import create_app
from pairavi.common.clock import today_ist
from pairavi.common.config import get_settings
from pairavi.common.db import make_engine, make_sessionmaker, platform_session, tenant_session
from pairavi.common.tokens import generate_keypair, sign
from pairavi.services.core_api.cases_routes import router as cases_router
from pairavi.services.core_api.diary_routes import router as diary_router
from pairavi.services.core_api.ecourts_routes import router as ecourts_router
from pairavi.services.core_api.fees_routes import router as fees_router
from pairavi.services.core_api.office_routes import router as office_router
from pairavi.services.core_api.routes import router as core_router
from pairavi.services.entitlement.routes import router as entitlement_router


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
            text(
                "TRUNCATE tenant, app_user, entitlement, usage_event, audit_event, "
                "tenant_profile, case_counter, court_case, case_party, hearing, case_fee, "
                "fee_payment CASCADE"
            )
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
        await s.execute(
            text("INSERT INTO tenant_profile (tenant_id, office_code) VALUES (:t, :c)"),
            {"t": tid, "c": f"C{label.upper()}"},
        )
        await s.execute(
            text("INSERT INTO case_counter (tenant_id, year, last) VALUES (:t, 2026, 1)"),
            {"t": tid},
        )
        case_id = (
            await s.execute(
                text(
                    "INSERT INTO court_case (tenant_id, court, case_type, matter_type, stage) "
                    "VALUES (:t, :court, 'RCS', 'civil', :stage) RETURNING id"
                ),
                {"t": tid, "court": f"Court {canary}", "stage": f"Stage {canary}"},
            )
        ).scalar_one()
        await s.execute(
            text("INSERT INTO case_party (tenant_id, case_id, side, name) VALUES (:t, :c, 1, :n)"),
            {"t": tid, "c": case_id, "n": f"Party {canary}"},
        )
        await s.execute(
            text(
                "INSERT INTO hearing (tenant_id, case_id, hearing_date, proceedings) "
                "VALUES (:t, :c, '2026-01-05', :p)"
            ),
            {"t": tid, "c": case_id, "p": f"Proceedings {canary}"},
        )
        await s.execute(
            text("INSERT INTO case_fee (tenant_id, case_id, agreed_total) VALUES (:t, :c, 50000)"),
            {"t": tid, "c": case_id},
        )
        await s.execute(
            text(
                "INSERT INTO fee_payment (tenant_id, case_id, paid_on, amount, mode, reference) "
                "VALUES (:t, :c, '2026-01-06', 1000, 'cash', :r)"
            ),
            {"t": tid, "c": case_id, "r": f"Ref {canary}"},
        )
    return Seeded(tenant_id=tid, canary=canary)


# --- signing keys and an in-process API client (core-api + entitlement routes together) ------


@dataclass
class Keys:
    auth_private: bytes
    auth_public: bytes
    ent_private: bytes
    ent_public: bytes


@pytest.fixture
def keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Keys]:
    auth_priv, auth_pub = generate_keypair()
    ent_priv, ent_pub = generate_keypair()
    files = {
        "AUTH_PUBLIC_KEY_FILE": ("auth_public.pem", auth_pub),
        "AUTH_PRIVATE_KEY_FILE": ("auth_private.pem", auth_priv),
        "ENTITLEMENT_PUBLIC_KEY_FILE": ("ent_public.pem", ent_pub),
        "ENTITLEMENT_PRIVATE_KEY_FILE": ("ent_private.pem", ent_priv),
    }
    for env, (name, data) in files.items():
        (tmp_path / name).write_bytes(data)
        monkeypatch.setenv(f"PAIRAVI_{env}", str(tmp_path / name))
    get_settings.cache_clear()
    yield Keys(auth_priv, auth_pub, ent_priv, ent_pub)
    get_settings.cache_clear()


class Api:
    def __init__(self, client: httpx.AsyncClient, keys: Keys, app: FastAPI) -> None:
        self.client = client
        self.keys = keys
        self.app = app

    def set_today(self, day: date) -> None:
        """Pin 'today' (India) for diary and hearing rules."""
        self.app.dependency_overrides[today_ist] = lambda: day

    def token(
        self,
        *,
        tenant_id: UUID | str | None = None,
        email: str | None = None,
        platform: bool = False,
        sub: str | None = None,
        verified: bool = True,
        private: bytes | None = None,
        ttl: int = 3600,
        issued_at: float | None = None,
    ) -> str:
        if platform:
            claims: dict[str, Any] = {"sub": sub or "staff-1", "role": "platform_admin"}
        else:
            claims = {
                "sub": sub or f"sub-{email}",
                "tenant_id": str(tenant_id),
                "email": email,
                "email_verified": verified,
            }
        return sign(
            claims,
            private or self.keys.auth_private,
            issuer="pairavi-dev",
            audience="pairavi",
            ttl_seconds=ttl,
            now=issued_at,
        )

    def platform(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token(platform=True)}"}

    async def create_tenant(self, name: str, admin_email: str) -> dict[str, Any]:
        r = await self.client.post(
            "/v1/platform/tenants",
            headers=self.platform(),
            json={
                "name": name,
                "state": "MP",
                "district": "Indore",
                "admin_email": admin_email,
                "admin_name": "Admin " + name,
            },
        )
        assert r.status_code == 201, r.text
        body: dict[str, Any] = r.json()
        return body

    async def chamber(self, name: str, admin_email: str) -> tuple[str, dict[str, str]]:
        """Create a chamber and sign in as its admin: (tenant_id, headers)."""
        t = await self.create_tenant(name, admin_email)
        return t["tenant_id"], await self.headers(t["tenant_id"], admin_email)

    async def headers(self, tenant_id: UUID | str, email: str, **kw: Any) -> dict[str, str]:
        """Sign in, fetch an entitlement claim, return both headers."""
        auth = {"Authorization": f"Bearer {self.token(tenant_id=tenant_id, email=email, **kw)}"}
        r = await self.client.post("/v1/entitlement/claim", headers=auth)
        assert r.status_code == 200, r.text
        return {**auth, "X-Entitlement-Claim": r.json()["claim"]}

    async def set_entitlement(self, tenant_id: UUID | str, **changes: Any) -> httpx.Response:
        return await self.client.put(
            f"/v1/platform/entitlements/{tenant_id}", headers=self.platform(), json=changes
        )

    async def add_user(
        self, admin_headers: dict[str, str], email: str, role: str, name: str | None = None
    ) -> dict[str, Any]:
        r = await self.client.post(
            "/v1/users",
            headers=admin_headers,
            json={"email": email, "full_name": name or email, "role": role},
        )
        assert r.status_code == 201, r.text
        body: dict[str, Any] = r.json()
        return body


@pytest.fixture
async def api(keys: Keys, maker: async_sessionmaker[AsyncSession]) -> AsyncIterator[Api]:
    app = create_app("test")
    app.include_router(core_router)
    app.include_router(office_router)
    app.include_router(ecourts_router)
    app.include_router(cases_router)
    app.include_router(diary_router)
    app.include_router(fees_router)
    app.include_router(entitlement_router)
    app.state.sessionmaker = maker
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield Api(client, keys, app)
