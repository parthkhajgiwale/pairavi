"""Cross-tenant isolation tests (NFR-05, AI-GEN-02, FR-ONB-01).

If any of these fail, tenant data can leak. Do not "fix" a failure by changing the test.
"""

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pairavi.common.db import make_sessionmaker, platform_session, tenant_session
from tests.conftest import seed_tenant

# One full-table dump per table, with no WHERE clause: RLS alone must do the filtering.
DUMPS = {
    "tenant": "SELECT row_to_json(t)::text FROM tenant t",
    "app_user": "SELECT row_to_json(t)::text FROM app_user t",
    "entitlement": "SELECT row_to_json(t)::text FROM entitlement t",
    "usage_event": "SELECT row_to_json(t)::text FROM usage_event t",
    "audit_event": "SELECT row_to_json(t)::text FROM audit_event t",
    "tenant_profile": "SELECT row_to_json(t)::text FROM tenant_profile t",
    "case_counter": "SELECT row_to_json(t)::text FROM case_counter t",
    "court_case": "SELECT row_to_json(t)::text FROM court_case t",
    "case_party": "SELECT row_to_json(t)::text FROM case_party t",
    "hearing": "SELECT row_to_json(t)::text FROM hearing t",
    "case_fee": "SELECT row_to_json(t)::text FROM case_fee t",
    "fee_payment": "SELECT row_to_json(t)::text FROM fee_payment t",
}

Maker = async_sessionmaker[AsyncSession]


async def test_app_role_cannot_bypass_rls(maker: Maker) -> None:
    async with maker() as s:
        row = (
            await s.execute(
                text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
            )
        ).one()
        assert row.rolsuper is False
        assert row.rolbypassrls is False
        owned = (
            await s.execute(text("SELECT count(*) FROM pg_tables WHERE tableowner = current_user"))
        ).scalar_one()
        assert owned == 0, "the app role must not own any table (owners can bypass RLS)"


async def test_every_table_has_forced_rls(maker: Maker) -> None:
    async with maker() as s:
        rows = (
            await s.execute(
                text(
                    "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                    "WHERE relname = ANY(:names) AND relkind = 'r'"
                ),
                {"names": list(DUMPS)},
            )
        ).all()
    assert {r.relname for r in rows} == set(DUMPS)
    for r in rows:
        assert r.relrowsecurity and r.relforcerowsecurity, f"RLS not forced on {r.relname}"


async def test_no_tenant_context_sees_nothing(maker: Maker) -> None:
    await seed_tenant(maker, "A")
    async with maker() as s:
        for table, sql in DUMPS.items():
            assert (await s.execute(text(sql))).all() == [], f"{table} leaked without context"


async def test_canary_never_crosses_tenants(maker: Maker) -> None:
    a = await seed_tenant(maker, "A")
    b = await seed_tenant(maker, "B")
    for me, other in ((a, b), (b, a)):
        async with tenant_session(maker, me.tenant_id) as s:
            seen = ""
            for sql in DUMPS.values():
                seen += "".join((await s.execute(text(sql))).scalars().all())
        assert me.canary in seen, "tenant cannot see its own data"
        assert other.canary not in seen, f"{other.canary} leaked into {me.canary}"


async def test_cannot_insert_for_another_tenant(maker: Maker) -> None:
    a = await seed_tenant(maker, "A")
    b = await seed_tenant(maker, "B")
    with pytest.raises(ProgrammingError):  # RLS WITH CHECK violation
        async with tenant_session(maker, a.tenant_id) as s:
            await s.execute(
                text(
                    "INSERT INTO usage_event (tenant_id, kind, quantity) "
                    "VALUES (:t, 'ocr_pages', 1)"
                ),
                {"t": b.tenant_id},
            )


async def test_cannot_update_or_delete_another_tenants_rows(maker: Maker) -> None:
    a = await seed_tenant(maker, "A")
    b = await seed_tenant(maker, "B")
    async with tenant_session(maker, a.tenant_id) as s:
        upd = await s.execute(
            text("UPDATE app_user SET full_name = 'hacked' WHERE tenant_id = :t"),
            {"t": b.tenant_id},
        )
        dele = await s.execute(
            text("DELETE FROM usage_event WHERE tenant_id = :t"), {"t": b.tenant_id}
        )
        assert upd.rowcount == 0 and dele.rowcount == 0  # type: ignore[attr-defined]
    async with tenant_session(maker, b.tenant_id) as s:
        name = (await s.execute(text("SELECT full_name FROM app_user"))).scalar_one()
        assert name == f"Adv {b.canary}"


async def test_chamber_cannot_manage_tenants_or_use_platform_mode(maker: Maker) -> None:
    a = await seed_tenant(maker, "A")
    await seed_tenant(maker, "B")
    async with tenant_session(maker, a.tenant_id) as s:
        names = (await s.execute(text("SELECT name FROM tenant"))).scalars().all()
        assert names == [f"Chamber {a.canary}"]  # only its own tenant row
        with pytest.raises(ProgrammingError):
            await s.execute(
                text("INSERT INTO tenant (name, state, district) VALUES ('x','MP','x')")
            )


async def test_platform_sees_all_tenants(maker: Maker) -> None:
    await seed_tenant(maker, "A")
    await seed_tenant(maker, "B")
    async with platform_session(maker) as s:
        assert (await s.execute(text("SELECT count(*) FROM tenant"))).scalar_one() == 2
        assert (await s.execute(text("SELECT count(*) FROM entitlement"))).scalar_one() == 2
        # audit rows and case data (client activity) are not visible in platform mode
        for table in (
            "audit_event",
            "court_case",
            "case_party",
            "case_counter",
            "hearing",
            "case_fee",
            "fee_payment",
        ):
            sql = f"SELECT count(*) FROM {table}"  # noqa: S608 - fixed names
            assert (await s.execute(text(sql))).scalar_one() == 0, table
        # ...but Tanat support can see office profiles (to fix an office code)
        assert (await s.execute(text("SELECT count(*) FROM tenant_profile"))).scalar_one() == 2


async def test_audit_log_is_append_only(maker: Maker) -> None:
    a = await seed_tenant(maker, "A")
    with pytest.raises(DBAPIError):
        async with tenant_session(maker, a.tenant_id) as s:
            await s.execute(text("UPDATE audit_event SET action = 'edited'"))
    with pytest.raises(DBAPIError):
        async with tenant_session(maker, a.tenant_id) as s:
            await s.execute(text("DELETE FROM audit_event"))


async def test_tenant_context_does_not_leak_through_the_connection_pool(maker: Maker) -> None:
    """Same physical connection reused: the next request must not inherit the last tenant."""
    from pairavi.common.config import get_settings
    from pairavi.common.db import make_engine

    a = await seed_tenant(maker, "A")
    engine = make_engine(get_settings().test_database_url)
    pooled = make_sessionmaker(engine)
    try:
        async with tenant_session(pooled, a.tenant_id) as s:
            assert (await s.execute(text("SELECT count(*) FROM app_user"))).scalar_one() == 1
        async with pooled() as s, s.begin():  # no tenant context, likely the same connection
            assert (await s.execute(text("SELECT count(*) FROM app_user"))).scalar_one() == 0
            leftover = (
                await s.execute(text("SELECT current_setting('app.tenant_id', true)"))
            ).scalar_one()
            assert leftover in (None, "")
    finally:
        await engine.dispose()


async def test_unknown_tenant_id_sees_nothing(maker: Maker) -> None:
    await seed_tenant(maker, "A")
    async with tenant_session(maker, uuid4()) as s:
        for sql in DUMPS.values():
            assert (await s.execute(text(sql))).all() == []
