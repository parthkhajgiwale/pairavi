"""Case register SQL. Sessions are already scoped to a chamber; row-level security filters rows.

Column names that appear inside SQL text come only from the fixed COLUMNS list below,
never from user input. Every value is passed as a bound parameter.
"""

from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pairavi.cases.fileno import file_no_pattern, format_file_no, ist_year, like_escape

Row = dict[str, Any]

COLUMNS = (
    "court", "bench", "case_type", "case_no", "case_year", "cnr", "filing_date", "matter_type",
    "law_regime", "fir_no", "police_station", "our_side", "acts_sections", "stage", "next_date",
    "next_purpose", "handling_advocate_id",
)  # fmt: skip
SELECT = (
    "SELECT c.id, c.file_no, "
    + ", ".join(f"c.{col}" for col in COLUMNS)
    + ", c.status, c.outcome, c.closed_on, c.created_at, c.updated_at FROM court_case c"
)


# --- numbering ---------------------------------------------------------------------------------


async def next_file_number(s: AsyncSession, tenant_id: UUID, year: int) -> int:
    """Atomic per chamber and year. Two people creating cases at once can never get the same
    number: the second waits on the counter row until the first transaction ends. Because the
    increment is in the same transaction as the case, a failed save leaves no gap."""
    r = await s.execute(
        text(
            "INSERT INTO case_counter (tenant_id, year, last) VALUES (:t, :y, 1) "
            "ON CONFLICT (tenant_id, year) DO UPDATE SET last = case_counter.last + 1 "
            "RETURNING last"
        ),
        {"t": tenant_id, "y": year},
    )
    return int(r.scalar_one())


async def backfill_file_numbers(s: AsyncSession, tenant_id: UUID, code: str) -> int:
    """Number existing cases in the order they were created (when the office code is first set)."""
    rows = (
        await s.execute(
            text(
                "SELECT id, created_at FROM court_case "
                "WHERE file_no IS NULL ORDER BY created_at, id"
            )
        )
    ).all()
    for row in rows:
        year = ist_year(row.created_at)
        n = await next_file_number(s, tenant_id, year)
        await s.execute(
            text("UPDATE court_case SET file_no = :f WHERE id = :id"),
            {"f": format_file_no(code, year, n), "id": row.id},
        )
    return len(rows)


# --- read --------------------------------------------------------------------------------------


async def attach_parties(s: AsyncSession, cases: list[Row]) -> list[Row]:
    if not cases:
        return cases
    r = await s.execute(
        text(
            "SELECT case_id, side, position, name, role_label FROM case_party "
            "WHERE case_id = ANY(CAST(:ids AS uuid[])) ORDER BY side, position"
        ),
        {"ids": [c["id"] for c in cases]},
    )
    by_case: dict[UUID, list[Row]] = {c["id"]: [] for c in cases}
    for p in r.mappings():
        by_case[p["case_id"]].append({k: p[k] for k in ("side", "position", "name", "role_label")})
    for c in cases:
        c["parties"] = by_case[c["id"]]
    return cases


async def get_case(s: AsyncSession, case_id: UUID) -> Row | None:
    r = await s.execute(text(SELECT + " WHERE c.id = :id"), {"id": case_id})
    row = r.mappings().first()
    if row is None:
        return None
    return (await attach_parties(s, [dict(row)]))[0]


async def list_cases(
    s: AsyncSession,
    *,
    q: str | None = None,
    file_no: str | None = None,
    matter_type: str | None = None,
    stage: str | None = None,
    advocate_id: UUID | None = None,
    court: str | None = None,
    status: str | None = None,
    next_from: date | None = None,
    next_to: date | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Row]:
    where: list[str] = []
    p: dict[str, Any] = {"limit": limit, "offset": offset}

    if q and q.split():
        # Every word must match somewhere (party name, number, CNR, court, type, file number).
        words = q.split()[:8]
        clauses = []
        for i, w in enumerate(words):
            p[f"w{i}"] = f"%{like_escape(w)}%"
            p[f"r{i}"] = w
            ors = [
                f"c.file_no ILIKE :w{i}",
                f"c.case_no ILIKE :w{i}",
                f"c.cnr ILIKE :w{i}",
                f"c.court ILIKE :w{i}",
                f"c.case_type ILIKE :w{i}",
                f"CAST(c.case_year AS text) = :r{i}",
                f"EXISTS (SELECT 1 FROM case_party pt WHERE pt.case_id = c.id "
                f"AND pt.name ILIKE :w{i})",
            ]
            fp = file_no_pattern(w)
            if fp:
                p[f"f{i}"] = fp[0]
                ors.append(f"c.file_no {'=' if fp[1] else 'LIKE'} :f{i}")
            clauses.append("(" + " OR ".join(ors) + ")")
        cond = " AND ".join(clauses)
        whole = file_no_pattern(q) if len(words) > 1 else None  # "2026 0014" typed with a space
        if whole:
            p["fw"] = whole[0]
            cond = f"(({cond}) OR c.file_no {'=' if whole[1] else 'LIKE'} :fw)"
        where.append(cond)

    if file_no:
        # Strict office-file-number lookup ("open file 14"): matches only the file number,
        # unlike `q`, which also looks inside CNRs, case numbers and names.
        fp = file_no_pattern(file_no)
        where.append(f"c.file_no {'=' if fp and fp[1] else 'LIKE'} :fno")
        p["fno"] = fp[0] if fp else ""

    if matter_type:
        where.append("c.matter_type = :mt")
        p["mt"] = matter_type
    if stage:
        where.append("c.stage ILIKE :stage")
        p["stage"] = f"%{like_escape(stage)}%"
    if advocate_id:
        where.append("c.handling_advocate_id = :adv")
        p["adv"] = advocate_id
    if court:
        where.append("c.court ILIKE :court")
        p["court"] = f"%{like_escape(court)}%"
    if status:
        where.append("c.status = :status")
        p["status"] = status
    if next_from:
        where.append("c.next_date >= :nf")
        p["nf"] = next_from
    if next_to:
        where.append("c.next_date <= :nt")
        p["nt"] = next_to

    sql = SELECT + (" WHERE " + " AND ".join(where) if where else "")
    sql += " ORDER BY c.updated_at DESC, c.id LIMIT :limit OFFSET :offset"
    r = await s.execute(text(sql), p)
    return await attach_parties(s, [dict(x) for x in r.mappings().all()])


# --- write -------------------------------------------------------------------------------------


async def _insert_parties(
    s: AsyncSession, tenant_id: UUID, case_id: UUID, parties: Sequence[Mapping[str, Any]]
) -> None:
    for position, party in enumerate(parties):
        await s.execute(
            text(
                "INSERT INTO case_party (tenant_id, case_id, side, position, name, role_label) "
                "VALUES (:t, :c, :side, :pos, :name, :role)"
            ),
            {
                "t": tenant_id,
                "c": case_id,
                "side": party["side"],
                "pos": position,
                "name": party["name"],
                "role": party.get("role_label"),
            },
        )


_INSERT = (
    "INSERT INTO court_case (tenant_id, created_by, "
    + ", ".join(COLUMNS)
    + ") VALUES (:tenant_id, :created_by, "
    + ", ".join(f":{col}" for col in COLUMNS)
    + ") RETURNING id"
)


async def create_case(
    s: AsyncSession,
    tenant_id: UUID,
    created_by: UUID,
    data: Mapping[str, Any],
    parties: Sequence[Mapping[str, Any]],
    office_code: str | None,
    now: datetime,
) -> Row:
    values = {col: data.get(col) for col in COLUMNS}
    values["acts_sections"] = list(data.get("acts_sections") or [])
    r = await s.execute(text(_INSERT), {**values, "tenant_id": tenant_id, "created_by": created_by})
    case_id: UUID = r.scalar_one()
    await _insert_parties(s, tenant_id, case_id, parties)
    if office_code:
        year = ist_year(now)
        n = await next_file_number(s, tenant_id, year)
        await s.execute(
            text("UPDATE court_case SET file_no = :f WHERE id = :id"),
            {"f": format_file_no(office_code, year, n), "id": case_id},
        )
    case = await get_case(s, case_id)
    if case is None:
        raise RuntimeError("case disappeared inside its own transaction")
    return case


async def update_case(
    s: AsyncSession,
    tenant_id: UUID,
    case_id: UUID,
    changes: Mapping[str, Any],
    parties: Sequence[Mapping[str, Any]] | None,
) -> Row | None:
    sets = [f"{col} = :{col}" for col in COLUMNS if col in changes]
    params: dict[str, Any] = {col: changes[col] for col in COLUMNS if col in changes}
    sets.append("updated_at = now()")
    r = await s.execute(
        text(f"UPDATE court_case SET {', '.join(sets)} WHERE id = :id RETURNING id"),
        {**params, "id": case_id},
    )
    if r.first() is None:
        return None
    if parties is not None:
        await s.execute(text("DELETE FROM case_party WHERE case_id = :c"), {"c": case_id})
        await _insert_parties(s, tenant_id, case_id, parties)
    return await get_case(s, case_id)


async def close_case(s: AsyncSession, case_id: UUID, outcome: str, closed_on: date) -> None:
    await s.execute(
        text(
            "UPDATE court_case SET status = 'closed', outcome = :o, closed_on = :d, "
            "updated_at = now() WHERE id = :id"
        ),
        {"o": outcome, "d": closed_on, "id": case_id},
    )


async def reopen_case(s: AsyncSession, case_id: UUID) -> None:
    await s.execute(
        text(
            "UPDATE court_case SET status = 'open', outcome = NULL, closed_on = NULL, "
            "updated_at = now() WHERE id = :id"
        ),
        {"id": case_id},
    )


async def cnr_in_use(s: AsyncSession, cnr: str, except_id: UUID | None = None) -> bool:
    r = await s.execute(
        text(
            "SELECT 1 FROM court_case WHERE cnr = :c "
            "AND (CAST(:x AS uuid) IS NULL OR id <> CAST(:x AS uuid))"
        ),
        {"c": cnr, "x": except_id},
    )
    return r.first() is not None


async def find_existing(
    s: AsyncSession,
    cnr: str | None,
    case_type: str | None,
    case_no: str | None,
    case_year: int | None,
) -> tuple[Row | None, str | None]:
    """Is this case already in the register? CNR first; otherwise case type + number + year.

    The second rule ignores a case that already has a *different* CNR: the same number can exist
    in two different courts, and those are two different cases."""
    if cnr:
        row = (
            (
                await s.execute(
                    text("SELECT id, file_no, cnr FROM court_case WHERE cnr = :c"), {"c": cnr}
                )
            )
            .mappings()
            .first()
        )
        if row:
            return dict(row), "cnr"
    if case_type and case_no and case_year:
        row = (
            (
                await s.execute(
                    text(
                        "SELECT id, file_no, cnr FROM court_case "
                        "WHERE case_no = :n AND case_year = :y "
                        "AND lower(case_type) = lower(:t) "
                        "AND (cnr IS NULL OR cnr = CAST(:c AS text)) ORDER BY created_at LIMIT 1"
                    ),
                    {"n": case_no, "y": case_year, "t": case_type, "c": cnr},
                )
            )
            .mappings()
            .first()
        )
        if row:
            return dict(row), "case_number"
    return None, None
