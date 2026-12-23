"""Office profile SQL. Sessions are already scoped to a chamber (see pairavi.common.db)."""

from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

Row = dict[str, Any]

DEFAULTS: Row = {
    "office_code": None,
    "letterhead_left": [],
    "letterhead_right": [],
    "clerks_can_see_fees": False,
}


async def get_profile(s: AsyncSession, tenant_id: UUID, *, lock: bool = False) -> Row | None:
    sql = (
        "SELECT office_code, letterhead_left, letterhead_right, clerks_can_see_fees "
        "FROM tenant_profile WHERE tenant_id = :t"
    )
    if lock:
        sql += " FOR UPDATE"
    row = (await s.execute(text(sql), {"t": tenant_id})).mappings().first()
    return dict(row) if row else None


async def profile_or_defaults(s: AsyncSession, tenant_id: UUID) -> Row:
    return await get_profile(s, tenant_id) or dict(DEFAULTS)


async def save_profile(s: AsyncSession, tenant_id: UUID, new: Row) -> None:
    await s.execute(
        text(
            "INSERT INTO tenant_profile (tenant_id, office_code, letterhead_left, "
            "letterhead_right, clerks_can_see_fees) "
            "VALUES (:t, :code, :left, :right, :fees) "
            "ON CONFLICT (tenant_id) DO UPDATE SET office_code = EXCLUDED.office_code, "
            "letterhead_left = EXCLUDED.letterhead_left, "
            "letterhead_right = EXCLUDED.letterhead_right, "
            "clerks_can_see_fees = EXCLUDED.clerks_can_see_fees, updated_at = now()"
        ),
        {
            "t": tenant_id,
            "code": new["office_code"],
            "left": list(new["letterhead_left"]),
            "right": list(new["letterhead_right"]),
            "fees": new["clerks_can_see_fees"],
        },
    )
