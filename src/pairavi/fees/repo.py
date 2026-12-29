"""Fee SQL. Sessions are already scoped to a chamber; row-level security filters rows.

Payments are never edited or hard-deleted: the database role cannot do it. A mistaken payment is
marked deleted (who, when) and drops out of every total. SQL text here is built only from fixed
strings; every value is a bound parameter.
"""

from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pairavi.cases import repo as cases_repo

Row = dict[str, Any]

PAYMENT_SELECT = (
    "SELECT p.id, p.case_id, p.paid_on, p.amount, p.mode, p.reference, p.received_by_id, "
    "u.full_name AS received_by_name, p.note, p.created_at, p.deleted_at "
    "FROM fee_payment p LEFT JOIN app_user u ON u.id = p.received_by_id"
)


# --- agreed total ------------------------------------------------------------------------------


async def get_agreed(s: AsyncSession, case_id: UUID) -> Decimal | None:
    r = await s.execute(
        text("SELECT agreed_total FROM case_fee WHERE case_id = :c"), {"c": case_id}
    )
    value: Decimal | None = r.scalar_one_or_none()
    return value


async def set_agreed(
    s: AsyncSession, tenant_id: UUID, case_id: UUID, amount: Decimal | None
) -> None:
    await s.execute(
        text(
            "INSERT INTO case_fee (tenant_id, case_id, agreed_total) VALUES (:t, :c, :a) "
            "ON CONFLICT (tenant_id, case_id) DO UPDATE SET agreed_total = EXCLUDED.agreed_total, "
            "updated_at = now()"
        ),
        {"t": tenant_id, "c": case_id, "a": amount},
    )


# --- payments ----------------------------------------------------------------------------------


async def add_payment(
    s: AsyncSession, tenant_id: UUID, case_id: UUID, created_by: UUID, data: Mapping[str, Any]
) -> Row:
    r = await s.execute(
        text(
            "INSERT INTO fee_payment (tenant_id, case_id, created_by, paid_on, amount, mode, "
            "reference, received_by_id, note) "
            "VALUES (:t, :c, :by, :on, :amt, :mode, :ref, :rcv, :note) RETURNING id"
        ),
        {
            "t": tenant_id,
            "c": case_id,
            "by": created_by,
            "on": data["paid_on"],
            "amt": data["amount"],
            "mode": data["mode"],
            "ref": data.get("reference"),
            "rcv": data.get("received_by_id"),
            "note": data.get("note"),
        },
    )
    payment = await get_payment(s, r.scalar_one())
    if payment is None:
        raise RuntimeError("payment disappeared inside its own transaction")
    return payment


async def get_payment(s: AsyncSession, payment_id: UUID) -> Row | None:
    r = await s.execute(text(PAYMENT_SELECT + " WHERE p.id = :id"), {"id": payment_id})
    row = r.mappings().first()
    return dict(row) if row else None


async def list_payments(s: AsyncSession, case_id: UUID) -> list[Row]:
    r = await s.execute(
        text(
            PAYMENT_SELECT
            + " WHERE p.case_id = :c AND p.deleted_at IS NULL "
            + "ORDER BY p.paid_on DESC, p.created_at DESC"
        ),
        {"c": case_id},
    )
    return [dict(x) for x in r.mappings().all()]


async def soft_delete(s: AsyncSession, payment_id: UUID, user_id: UUID) -> None:
    await s.execute(
        text(
            "UPDATE fee_payment SET deleted_at = now(), deleted_by = :u "
            "WHERE id = :id AND deleted_at IS NULL"
        ),
        {"u": user_id, "id": payment_id},
    )


# --- reports -----------------------------------------------------------------------------------


async def receipts(s: AsyncSession, start: date, end: date) -> list[Row]:
    r = await s.execute(
        text(
            "SELECT p.id AS payment_id, c.id, c.file_no, c.case_type, c.case_no, c.case_year, "
            "p.paid_on, p.amount, p.mode, p.reference, u.full_name AS received_by_name "
            "FROM fee_payment p JOIN court_case c ON c.id = p.case_id "
            "LEFT JOIN app_user u ON u.id = p.received_by_id "
            "WHERE p.deleted_at IS NULL AND p.paid_on >= :start AND p.paid_on <= :end "
            "ORDER BY p.paid_on, p.created_at"
        ),
        {"start": start, "end": end},
    )
    return await cases_repo.attach_parties(s, [dict(x) for x in r.mappings().all()])


async def dues(s: AsyncSession, status: str | None) -> list[Row]:
    """Cases with an agreed fee and money still to come, largest balance first."""
    where = "WHERE f.agreed_total IS NOT NULL"
    params: dict[str, Any] = {}
    if status:
        where += " AND c.status = :status"
        params["status"] = status
    r = await s.execute(
        text(
            "SELECT c.id, c.file_no, c.case_type, c.case_no, c.case_year, c.status, "
            "f.agreed_total, COALESCE(SUM(p.amount), 0) AS received, "
            "f.agreed_total - COALESCE(SUM(p.amount), 0) AS balance "
            "FROM case_fee f JOIN court_case c ON c.id = f.case_id "
            "LEFT JOIN fee_payment p ON p.case_id = c.id AND p.deleted_at IS NULL "
            f"{where} GROUP BY c.id, f.agreed_total "
            "HAVING f.agreed_total > COALESCE(SUM(p.amount), 0) "
            "ORDER BY balance DESC, c.file_no NULLS LAST"
        ),
        params,
    )
    return await cases_repo.attach_parties(s, [dict(x) for x in r.mappings().all()])
