"""End-to-end tests of tenants, sign-in, roles, entitlement, audit and metering through the API."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pairavi.common.db import tenant_session
from pairavi.common.tokens import generate_keypair
from pairavi.tenancy import repo
from tests.conftest import Api, Keys


async def new_chamber(api: Api, name: str, admin: str) -> tuple[str, dict[str, str]]:
    t = await api.create_tenant(name, admin)
    return t["tenant_id"], await api.headers(t["tenant_id"], admin)


# --- sign-in and tenant creation ---------------------------------------------------------------


async def test_platform_creates_tenant_and_admin_signs_in(api: Api) -> None:
    tid, h = await new_chamber(api, "Sharma Chamber", "admin@sharma.in")
    r = await api.client.get("/v1/me", headers=h)
    assert r.status_code == 200
    body = r.json()
    assert body["user"]["role"] == "chamber_admin"
    assert body["tenant_name"] == "Sharma Chamber"
    assert "manage_users" in body["capabilities"]


async def test_platform_lists_tenants(api: Api) -> None:
    await api.create_tenant("A", "a@a.in")
    await api.create_tenant("B", "b@b.in")
    r = await api.client.get("/v1/platform/tenants", headers=api.platform())
    assert [t["name"] for t in r.json()] == ["A", "B"]
    assert {t["status"] for t in r.json()} == {"trial"}


async def test_bad_tokens_are_401(api: Api) -> None:
    tid, _ = await new_chamber(api, "A", "a@a.in")
    other_priv, _ = generate_keypair()
    sign_in = f"Bearer {api.token(tenant_id=tid, email='a@a.in')}"
    forged = f"Bearer {api.token(tenant_id=tid, email='a@a.in', private=other_priv)}"
    old = datetime.now(UTC).timestamp() - 7200
    expired = f"Bearer {api.token(tenant_id=tid, email='a@a.in', issued_at=old)}"
    assert (await api.client.get("/v1/me", headers={"Authorization": sign_in})).status_code != 401
    cases = {
        "no header": {},
        "garbage": {"Authorization": "Bearer not-a-token"},
        "wrong key": {"Authorization": forged},
        "expired": {"Authorization": expired},
    }
    for name, headers in cases.items():
        r = await api.client.get("/v1/me", headers=headers)
        assert r.status_code == 401, name


async def test_platform_and_chamber_tokens_are_not_interchangeable(api: Api) -> None:
    tid, h = await new_chamber(api, "A", "a@a.in")
    assert (await api.client.get("/v1/platform/tenants", headers=h)).status_code == 403
    r = await api.client.get("/v1/me", headers=api.platform())
    assert r.status_code == 403


async def test_claim_cannot_be_used_as_sign_in(api: Api) -> None:
    _, h = await new_chamber(api, "A", "a@a.in")
    r = await api.client.get(
        "/v1/me", headers={"Authorization": f"Bearer {h['X-Entitlement-Claim']}"}
    )
    assert r.status_code == 401


# --- first sign-in binding ---------------------------------------------------------------------


async def test_account_cannot_be_taken_over_by_another_subject(api: Api) -> None:
    tid, _ = await new_chamber(api, "A", "admin@a.in")  # binds sub-admin@a.in
    attacker = api.token(tenant_id=tid, email="admin@a.in", sub="attacker")
    r = await api.client.post(
        "/v1/entitlement/claim", headers={"Authorization": f"Bearer {attacker}"}
    )
    assert r.status_code == 403


async def test_unverified_email_cannot_claim_an_account(api: Api) -> None:
    t = await api.create_tenant("A", "admin@a.in")
    r = await api.client.post(
        "/v1/entitlement/claim",
        headers={
            "Authorization": "Bearer "
            + api.token(tenant_id=t["tenant_id"], email="admin@a.in", verified=False)
        },
    )
    assert r.status_code == 403


# --- subscription enforcement ------------------------------------------------------------------


async def test_chamber_routes_require_a_claim(api: Api) -> None:
    tid, h = await new_chamber(api, "A", "a@a.in")
    no_claim = {"Authorization": h["Authorization"]}
    r = await api.client.get("/v1/me", headers=no_claim)
    assert r.status_code == 403 and "subscription_required" in r.text


async def test_claim_for_another_tenant_is_refused(api: Api) -> None:
    a, ha = await new_chamber(api, "A", "a@a.in")
    b, hb = await new_chamber(api, "B", "b@b.in")
    stolen = {
        "Authorization": ha["Authorization"],
        "X-Entitlement-Claim": hb["X-Entitlement-Claim"],
    }
    assert (await api.client.get("/v1/me", headers=stolen)).status_code == 403


async def test_suspend_blocks_new_claims_and_reactivate_restores(api: Api) -> None:
    tid, _ = await new_chamber(api, "A", "a@a.in")
    assert (await api.set_entitlement(tid, status="suspended")).status_code == 200
    auth = {"Authorization": f"Bearer {api.token(tenant_id=tid, email='a@a.in')}"}
    assert (await api.client.post("/v1/entitlement/claim", headers=auth)).status_code == 403
    assert (await api.set_entitlement(tid, status="active")).status_code == 200
    assert (await api.client.post("/v1/entitlement/claim", headers=auth)).status_code == 200


async def test_grace_period(api: Api) -> None:
    tid, _ = await new_chamber(api, "A", "a@a.in")
    auth = {"Authorization": f"Bearer {api.token(tenant_id=tid, email='a@a.in')}"}
    await api.set_entitlement(tid, status="grace")  # default grace window
    r = await api.client.post("/v1/entitlement/claim", headers=auth)
    assert r.status_code == 200 and r.json()["status"] == "grace"
    past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    await api.set_entitlement(tid, status="grace", grace_ends_at=past)
    assert (await api.client.post("/v1/entitlement/claim", headers=auth)).status_code == 403


async def test_only_platform_can_change_entitlement(api: Api) -> None:
    tid, h = await new_chamber(api, "A", "a@a.in")
    r = await api.client.put(f"/v1/platform/entitlements/{tid}", headers=h, json={"max_users": 999})
    assert r.status_code == 403


# --- users, roles, limits ----------------------------------------------------------------------


async def test_admin_manages_users_and_role_is_enforced(api: Api) -> None:
    tid, ha = await new_chamber(api, "A", "a@a.in")
    await api.add_user(ha, "adv@a.in", "advocate")
    hadv = await api.headers(tid, "adv@a.in")
    assert (await api.client.get("/v1/users", headers=hadv)).status_code == 403
    assert (await api.client.get("/v1/audit", headers=hadv)).status_code == 403
    r = await api.client.post(
        "/v1/users", headers=hadv, json={"email": "x@a.in", "full_name": "X", "role": "clerk"}
    )
    assert r.status_code == 403
    assert (await api.client.get("/v1/me", headers=hadv)).status_code == 200


async def test_duplicate_email_is_409_case_insensitive(api: Api) -> None:
    _, ha = await new_chamber(api, "A", "a@a.in")
    await api.add_user(ha, "clerk@a.in", "clerk")
    r = await api.client.post(
        "/v1/users", headers=ha, json={"email": "CLERK@a.in", "full_name": "Dup", "role": "clerk"}
    )
    assert r.status_code == 409


async def test_same_email_allowed_in_different_chambers(api: Api) -> None:
    _, ha = await new_chamber(api, "A", "a@a.in")
    _, hb = await new_chamber(api, "B", "b@b.in")
    await api.add_user(ha, "shared@x.in", "clerk")
    await api.add_user(hb, "shared@x.in", "clerk")


async def test_plan_user_limit(api: Api) -> None:
    tid, ha = await new_chamber(api, "A", "a@a.in")
    await api.set_entitlement(tid, max_users=2)
    await api.add_user(ha, "one@a.in", "clerk")
    r = await api.client.post(
        "/v1/users", headers=ha, json={"email": "two@a.in", "full_name": "T", "role": "clerk"}
    )
    assert r.status_code == 409 and "limit" in r.text


async def test_role_change_and_deactivation_apply_immediately(api: Api) -> None:
    tid, ha = await new_chamber(api, "A", "a@a.in")
    adv = await api.add_user(ha, "adv@a.in", "advocate")
    hadv = await api.headers(tid, "adv@a.in")
    assert (await api.client.get("/v1/users", headers=hadv)).status_code == 403
    r = await api.client.patch(f"/v1/users/{adv['id']}", headers=ha, json={"role": "chamber_admin"})
    assert r.status_code == 200
    assert (
        await api.client.get("/v1/users", headers=hadv)
    ).status_code == 200  # same token + claim
    await api.client.patch(f"/v1/users/{adv['id']}", headers=ha, json={"is_active": False})
    assert (await api.client.get("/v1/me", headers=hadv)).status_code == 403


async def test_chamber_keeps_at_least_one_admin(api: Api) -> None:
    tid, ha = await new_chamber(api, "A", "a@a.in")
    me = (await api.client.get("/v1/me", headers=ha)).json()["user"]
    r = await api.client.patch(f"/v1/users/{me['id']}", headers=ha, json={"is_active": False})
    assert r.status_code == 409
    r = await api.client.patch(f"/v1/users/{me['id']}", headers=ha, json={"role": "clerk"})
    assert r.status_code == 409
    await api.add_user(ha, "second@a.in", "chamber_admin")
    r = await api.client.patch(f"/v1/users/{me['id']}", headers=ha, json={"role": "clerk"})
    assert r.status_code == 200


async def test_invalid_input_is_422(api: Api) -> None:
    _, ha = await new_chamber(api, "A", "a@a.in")
    for body in (
        {"email": "not-an-email", "full_name": "X", "role": "clerk"},
        {"email": "x@a.in", "full_name": "X", "role": "superuser"},
        {"email": "x@a.in", "full_name": "", "role": "clerk"},
    ):
        assert (await api.client.post("/v1/users", headers=ha, json=body)).status_code == 422


# --- isolation through the API -----------------------------------------------------------------


async def test_no_data_crosses_chambers_via_the_api(api: Api) -> None:
    a, ha = await new_chamber(api, "Chamber A", "a@a.in")
    b, hb = await new_chamber(api, "Chamber B", "b@b.in")
    await api.add_user(hb, "secret@b.in", "advocate", name="CANARY-B-SECRET")
    for path in ("/v1/users", "/v1/audit", "/v1/me", "/v1/usage/summary"):
        text = (await api.client.get(path, headers=ha)).text
        assert "CANARY-B" not in text and "b@b.in" not in text and "Chamber B" not in text, path
    # A cannot touch B's user by id
    b_users = (await api.client.get("/v1/users", headers=hb)).json()
    victim = next(u for u in b_users if u["email"] == "secret@b.in")
    r = await api.client.patch(f"/v1/users/{victim['id']}", headers=ha, json={"is_active": False})
    assert r.status_code == 404


# --- audit and metering ------------------------------------------------------------------------


async def test_audit_records_chamber_and_platform_actions(api: Api) -> None:
    tid, ha = await new_chamber(api, "A", "a@a.in")
    await api.add_user(ha, "c@a.in", "clerk")
    await api.set_entitlement(tid, plan="standard")
    events = (await api.client.get("/v1/audit", headers=ha)).json()
    actions = [e["action"] for e in events]
    assert {"tenant.created", "user.created", "entitlement.updated"} <= set(actions)
    created = next(e for e in events if e["action"] == "tenant.created")
    # Tanat staff actions are visible to the chamber (NFR-11)
    assert created["actor_label"].startswith("platform:")
    user_created = next(e for e in events if e["action"] == "user.created")
    assert user_created["actor_user_id"] is not None and user_created["request_id"]
    assert "c@a.in" not in str(events)  # no personal data in audit detail


async def test_usage_summary_counts_only_own_tenant(
    api: Api, maker: async_sessionmaker[AsyncSession]
) -> None:
    a, ha = await new_chamber(api, "A", "a@a.in")
    b, _ = await new_chamber(api, "B", "b@b.in")
    async with tenant_session(maker, UUID(a)) as s:
        await repo.record_usage(s, UUID(a), "dictation_seconds", 5400)  # 1.5 h
        await repo.record_usage(s, UUID(a), "ocr_pages", 20)
    async with tenant_session(maker, UUID(b)) as s:
        await repo.record_usage(s, UUID(b), "dictation_seconds", 99999)
    r = (await api.client.get("/v1/usage/summary", headers=ha)).json()
    assert r["usage"] == {"dictation_seconds": 5400.0, "ocr_pages": 20.0}
    assert r["dictation_hours_used"] == 1.5
    assert r["limits"]["max_users"] == 5


async def test_real_services_expose_the_routes(keys: Keys) -> None:
    from pairavi.services.core_api.main import app as core
    from pairavi.services.entitlement.main import app as ent

    assert "/v1/platform/tenants" in core.openapi()["paths"]
    assert "/v1/entitlement/claim" in ent.openapi()["paths"]
