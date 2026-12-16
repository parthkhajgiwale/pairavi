"""SQL for tenants, users, entitlement, audit and metering.

Every function takes a session that is ALREADY scoped by tenant_session() or platform_session();
row-level security does the filtering. Nothing here builds SQL from user input.
"""

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

Row = dict[str, Any]

IST = timezone(timedelta(hours=5, minutes=30))  # India has no daylight saving


def _one(rows: Any) -> Row | None:
    row = rows.mappings().first()
    return dict(row) if row else None


# --- tenants (platform) ------------------------------------------------------------------


async def create_tenant(s: AsyncSession, name: str, state: str, district: str) -> UUID:
    r = await s.execute(
        text("INSERT INTO tenant (name, state, district) VALUES (:n, :st, :d) RETURNING id"),
        {"n": name, "st": state, "d": district},
    )
    tid: UUID = r.scalar_one()
    await s.execute(text("INSERT INTO entitlement (tenant_id) VALUES (:t)"), {"t": tid})
    return tid


async def list_tenants(s: AsyncSession) -> list[Row]:
    r = await s.execute(
        text(
            "SELECT t.id, t.name, t.state, t.district, t.created_at, "
            "e.status, e.plan, e.max_users "
            "FROM tenant t LEFT JOIN entitlement e ON e.tenant_id = t.id "
            "ORDER BY t.created_at"
        )
    )
    return [dict(x) for x in r.mappings().all()]


async def get_tenant(s: AsyncSession) -> Row | None:
    """The current tenant's own row (RLS leaves only one)."""
    return _one(await s.execute(text("SELECT id, name, state, district FROM tenant")))


# --- entitlement -------------------------------------------------------------------------


async def get_entitlement(s: AsyncSession, tenant_id: UUID) -> Row | None:
    return _one(
        await s.execute(text("SELECT * FROM entitlement WHERE tenant_id = :t"), {"t": tenant_id})
    )


async def update_entitlement(
    s: AsyncSession, tenant_id: UUID, changes: Mapping[str, Any], grace_days: int
) -> Row | None:
    """Partial update. Only keys present in `changes` are applied."""
    cur = await get_entitlement(s, tenant_id)
    if cur is None:
        return None
    new = {**cur, **changes}
    if new["status"] == "grace":
        if changes.get("grace_ends_at") is None and cur["status"] != "grace":
            new["grace_ends_at"] = datetime.now(UTC) + timedelta(days=grace_days)
    else:
        new["grace_ends_at"] = None
    import json

    await s.execute(
        text(
            "UPDATE entitlement SET status = :status, plan = :plan, max_users = :max_users, "
            "max_dictation_hours = :hrs, max_storage_gb = :gb, "
            "languages = CAST(:langs AS text[]), features = CAST(:feat AS jsonb), "
            "grace_ends_at = :grace, updated_at = now() WHERE tenant_id = :t"
        ),
        {
            "status": new["status"],
            "plan": new["plan"],
            "max_users": new["max_users"],
            "hrs": new["max_dictation_hours"],
            "gb": new["max_storage_gb"],
            "langs": list(new["languages"]),
            "feat": json.dumps(new["features"]),
            "grace": new["grace_ends_at"],
            "t": tenant_id,
        },
    )
    return await get_entitlement(s, tenant_id)


# --- users -------------------------------------------------------------------------------

USER_COLS = "id, tenant_id, email, full_name, role, is_active, created_at"


async def resolve_user(
    s: AsyncSession, subject: str, email: str | None, email_verified: bool
) -> Row | None:
    """Find the account for a sign-in. The first time someone signs in, the account created
    for their e-mail address is bound to their sign-in subject (only if the e-mail is verified)."""
    row = _one(
        await s.execute(
            text(f"SELECT {USER_COLS} FROM app_user WHERE external_subject = :sub"),  # noqa: S608
            {"sub": subject},
        )
    )
    if row or not (email and email_verified):
        return row
    row = _one(
        await s.execute(
            text(
                f"SELECT {USER_COLS} FROM app_user "  # noqa: S608
                "WHERE lower(email) = lower(:e) AND external_subject IS NULL"
            ),
            {"e": email},
        )
    )
    if row:
        await s.execute(
            text("UPDATE app_user SET external_subject = :sub WHERE id = :id"),
            {"sub": subject, "id": row["id"]},
        )
    return row


async def list_users(s: AsyncSession) -> list[Row]:
    r = await s.execute(text(f"SELECT {USER_COLS} FROM app_user ORDER BY created_at"))  # noqa: S608
    return [dict(x) for x in r.mappings().all()]


async def get_user(s: AsyncSession, user_id: UUID) -> Row | None:
    return _one(
        await s.execute(
            text(f"SELECT {USER_COLS} FROM app_user WHERE id = :id"),  # noqa: S608
            {"id": user_id},
        )
    )


_INSERT_USER = (
    "INSERT INTO app_user (tenant_id, email, full_name, role) "
    "VALUES (:t, :e, :n, :r) RETURNING " + USER_COLS
)  # noqa: S608


async def create_user(
    s: AsyncSession, tenant_id: UUID, email: str, full_name: str, role: str
) -> Row:
    r = await s.execute(
        text(_INSERT_USER),
        {"t": tenant_id, "e": email, "n": full_name, "r": role},
    )
    return dict(r.mappings().one())


async def update_user(
    s: AsyncSession, user_id: UUID, role: str | None, is_active: bool | None
) -> Row | None:
    await s.execute(
        text(
            "UPDATE app_user SET role = COALESCE(CAST(:role AS text), role), "
            "is_active = COALESCE(CAST(:active AS boolean), is_active) WHERE id = :id"
        ),
        {"role": role, "active": is_active, "id": user_id},
    )
    return await get_user(s, user_id)


async def count_active_users(s: AsyncSession) -> int:
    r = await s.execute(text("SELECT count(*) FROM app_user WHERE is_active"))
    return int(r.scalar_one())


async def count_active_admins(s: AsyncSession) -> int:
    r = await s.execute(
        text("SELECT count(*) FROM app_user WHERE is_active AND role = 'chamber_admin'")
    )
    return int(r.scalar_one())


# --- audit (ids and metadata only - never client content) ----------------------------------


async def write_audit(
    s: AsyncSession,
    tenant_id: UUID,
    *,
    actor_user_id: UUID | None,
    actor_label: str | None,
    action: str,
    entity: str | None = None,
    entity_id: str | None = None,
    request_id: str | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    import json

    await s.execute(
        text(
            "INSERT INTO audit_event (tenant_id, actor_user_id, actor_label, action, entity, "
            "entity_id, request_id, detail) "
            "VALUES (:t, :u, :l, :a, :e, :eid, :rid, CAST(:d AS jsonb))"
        ),
        {
            "t": tenant_id,
            "u": actor_user_id,
            "l": actor_label,
            "a": action,
            "e": entity,
            "eid": entity_id,
            "rid": request_id,
            "d": json.dumps(detail or {}),
        },
    )


async def list_audit(s: AsyncSession, limit: int) -> list[Row]:
    r = await s.execute(
        text(
            "SELECT id, actor_user_id, actor_label, action, entity, entity_id, request_id, "
            "detail, occurred_at FROM audit_event ORDER BY id DESC LIMIT :n"
        ),
        {"n": limit},
    )
    return [dict(x) for x in r.mappings().all()]


# --- metering (FR-PLT-03) ------------------------------------------------------------------


async def record_usage(
    s: AsyncSession, tenant_id: UUID, kind: str, quantity: float, ref: str | None = None
) -> None:
    await s.execute(
        text("INSERT INTO usage_event (tenant_id, kind, quantity, ref) VALUES (:t, :k, :q, :r)"),
        {"t": tenant_id, "k": kind, "q": quantity, "r": ref},
    )


def month_start(now: datetime) -> datetime:
    local = now.astimezone(IST)
    return local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


async def usage_totals(s: AsyncSession, since: datetime) -> dict[str, float]:
    r = await s.execute(
        text(
            "SELECT kind, sum(quantity) AS total FROM usage_event "
            "WHERE occurred_at >= :since GROUP BY kind"
        ),
        {"since": since},
    )
    return {row.kind: float(row.total) for row in r}
