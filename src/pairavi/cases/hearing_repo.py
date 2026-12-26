"""Hearing history and diary queries. Sessions are already scoped to a chamber."""

from collections.abc import Mapping
from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pairavi.cases import repo as cases_repo
from pairavi.cases.fileno import like_escape

Row = dict[str, Any]

HEARING_COLS = (
    "id, case_id, hearing_date, purpose, proceedings, order_summary, next_date, next_purpose, "
    "attended_by_id, created_at"
)
EDITABLE = ("purpose", "proceedings", "order_summary", "attended_by_id")


async def create_hearing(
    s: AsyncSession, tenant_id: UUID, case_id: UUID, created_by: UUID, data: Mapping[str, Any]
) -> Row:
    r = await s.execute(
        text(
            "INSERT INTO hearing (tenant_id, case_id, created_by, hearing_date, purpose, "
            "proceedings, order_summary, next_date, next_purpose, attended_by_id) "
            "VALUES (:t, :c, :by, :hd, :purpose, :proc, :order, :nd, :np, :att) "
            "RETURNING " + HEARING_COLS
        ),
        {
            "t": tenant_id,
            "c": case_id,
            "by": created_by,
            "hd": data["hearing_date"],
            "purpose": data.get("purpose"),
            "proc": data.get("proceedings"),
            "order": data.get("order_summary"),
            "nd": data.get("next_date"),
            "np": data.get("next_purpose"),
            "att": data.get("attended_by_id"),
        },
    )
    return dict(r.mappings().one())


async def list_hearings(s: AsyncSession, case_id: UUID) -> list[Row]:
    r = await s.execute(
        text(
            f"SELECT {HEARING_COLS} FROM hearing WHERE case_id = :c "
            "ORDER BY hearing_date DESC, created_at DESC"
        ),
        {"c": case_id},
    )
    return [dict(x) for x in r.mappings().all()]


async def get_hearing(s: AsyncSession, hearing_id: UUID) -> Row | None:
    r = await s.execute(
        text(f"SELECT {HEARING_COLS} FROM hearing WHERE id = :id"), {"id": hearing_id}
    )
    row = r.mappings().first()
    return dict(row) if row else None


async def update_hearing(
    s: AsyncSession, hearing_id: UUID, changes: Mapping[str, Any]
) -> Row | None:
    sets = [f"{col} = :{col}" for col in EDITABLE if col in changes]
    params = {col: changes[col] for col in EDITABLE if col in changes}
    sets.append("updated_at = now()")
    await s.execute(
        text(f"UPDATE hearing SET {', '.join(sets)} WHERE id = :id"), {**params, "id": hearing_id}
    )
    return await get_hearing(s, hearing_id)


async def latest_hearing_date(s: AsyncSession, case_id: UUID) -> date | None:
    r = await s.execute(
        text("SELECT max(hearing_date) FROM hearing WHERE case_id = :c"), {"c": case_id}
    )
    result: date | None = r.scalar_one()
    return result


async def apply_to_case(
    s: AsyncSession,
    case_id: UUID,
    next_date: date | None,
    next_purpose: str | None,
    stage: str | None,
) -> None:
    """The newest hearing decides the case's next date and purpose; the stage changes only if
    the hearing names one."""
    await s.execute(
        text(
            "UPDATE court_case SET next_date = :nd, next_purpose = :np, "
            "stage = COALESCE(CAST(:stage AS text), stage), updated_at = now() WHERE id = :id"
        ),
        {"nd": next_date, "np": next_purpose, "stage": stage, "id": case_id},
    )


# --- diary -------------------------------------------------------------------------------------

DIARY_SELECT = (
    "SELECT c.id, c.file_no, c.court, c.bench, c.case_type, c.case_no, c.case_year, c.stage, "
    "c.next_date, c.next_purpose AS purpose, c.handling_advocate_id AS advocate_id, "
    "u.full_name AS advocate_name "
    "FROM court_case c LEFT JOIN app_user u ON u.id = c.handling_advocate_id"
)


async def diary_rows(
    s: AsyncSession,
    start: date,
    end: date,
    advocate_id: UUID | None = None,
    court: str | None = None,
) -> list[Row]:
    where = ["c.status = 'open'", "c.next_date >= :start", "c.next_date <= :end"]
    p: dict[str, Any] = {"start": start, "end": end}
    if advocate_id:
        where.append("c.handling_advocate_id = :adv")
        p["adv"] = advocate_id
    if court:
        where.append("c.court ILIKE :court")
        p["court"] = f"%{like_escape(court)}%"
    sql = (
        DIARY_SELECT
        + " WHERE "
        + " AND ".join(where)
        + " ORDER BY c.next_date, lower(c.court), c.file_no NULLS LAST, c.created_at"
    )
    r = await s.execute(text(sql), p)
    return await cases_repo.attach_parties(s, [dict(x) for x in r.mappings().all()])


async def missing_next_date(s: AsyncSession, today: date) -> list[Row]:
    """Open cases that need attention: no next date at all, or a next date that has passed."""
    r = await s.execute(
        text(
            "SELECT c.id, c.file_no, c.court, c.bench, c.case_type, c.case_no, c.case_year, "
            "c.stage, c.next_date, c.next_purpose AS purpose, "
            "c.handling_advocate_id AS advocate_id, u.full_name AS advocate_name, "
            "(SELECT max(h.hearing_date) FROM hearing h WHERE h.case_id = c.id) "
            "AS last_hearing_date, "
            "CASE WHEN c.next_date IS NULL THEN 'no_next_date' ELSE 'date_passed' END AS reason "
            "FROM court_case c LEFT JOIN app_user u ON u.id = c.handling_advocate_id "
            "WHERE c.status = 'open' AND (c.next_date IS NULL OR c.next_date < :today) "
            "ORDER BY c.next_date NULLS FIRST, lower(c.court), c.file_no NULLS LAST"
        ),
        {"today": today},
    )
    return await cases_repo.attach_parties(s, [dict(x) for x in r.mappings().all()])
