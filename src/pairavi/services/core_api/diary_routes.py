"""Hearings, the daily diary and the missing-next-date list (FR-CAS-06, FR-DRY-01, 04, 05)."""

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from pairavi.cases import hearing_repo as hrepo
from pairavi.cases import repo as cases_repo
from pairavi.cases.diary import View, diary_window, group_days, parties_title
from pairavi.cases.hearing_schemas import (
    DiaryOut,
    HearingCreate,
    HearingOut,
    HearingUpdate,
    MissingCase,
)
from pairavi.common.clock import today_ist
from pairavi.common.deps import Ctx, require
from pairavi.tenancy import repo as tenancy_repo

router = APIRouter(prefix="/v1")

CaseReader = Annotated[Ctx, Depends(require("cases_view"))]
DiaryReader = Annotated[Ctx, Depends(require("diary_view"))]
DiaryEditor = Annotated[Ctx, Depends(require("diary_edit"))]
Today = Annotated[date, Depends(today_ist)]


async def _check_attendee(s: AsyncSession, user_id: UUID | None) -> None:
    if user_id is None:
        return
    user = await tenancy_repo.get_user(s, user_id)  # row-level security: own chamber only
    if user is None or not user["is_active"]:
        raise HTTPException(422, "attended_by must be an active user of this chamber")


# --- hearing history ---------------------------------------------------------------------------


@router.post("/cases/{case_id}/hearings", status_code=201, response_model=HearingOut)
async def record_hearing(
    case_id: UUID, body: HearingCreate, ctx: DiaryEditor, today: Today
) -> HearingOut:
    """After-court update: what happened and the next date, in one step."""
    hearing_date = body.hearing_date or today
    if hearing_date > today:
        raise HTTPException(422, "a hearing that has not happened yet cannot be recorded")
    if body.next_date and body.next_date < hearing_date:
        raise HTTPException(422, "next_date cannot be before the hearing date")
    async with ctx.tx() as s:
        case = await cases_repo.get_case(s, case_id)
        if case is None:
            raise HTTPException(404, "case not found")
        if case["status"] == "closed":
            raise HTTPException(409, "the case is closed; reopen it to record a hearing")
        await _check_attendee(s, body.attended_by_id)
        latest = await hrepo.latest_hearing_date(s, case_id)
        data = {**body.model_dump(), "hearing_date": hearing_date}
        hearing = await hrepo.create_hearing(
            s, ctx.principal.tenant_id, case_id, ctx.principal.user_id, data
        )
        # Only the newest hearing decides the case's next date; adding an older hearing to
        # complete the history must not overwrite it.
        applied = latest is None or hearing_date >= latest
        if applied:
            await hrepo.apply_to_case(s, case_id, body.next_date, body.next_purpose, body.stage)
        await ctx.audit(
            s, "hearing.recorded", "case", str(case_id),
            {
                "hearing_id": str(hearing["id"]),
                "hearing_date": hearing_date.isoformat(),
                "next_date": body.next_date.isoformat() if body.next_date else None,
                "applied_to_case": applied,
            },
        )  # fmt: skip
    return HearingOut(**hearing, applied_to_case=applied)


@router.get("/cases/{case_id}/hearings", response_model=list[HearingOut])
async def list_hearings(case_id: UUID, ctx: CaseReader) -> list[HearingOut]:
    async with ctx.tx() as s:
        if await cases_repo.get_case(s, case_id) is None:
            raise HTTPException(404, "case not found")
        rows = await hrepo.list_hearings(s, case_id)
    return [HearingOut(**r) for r in rows]


@router.patch("/hearings/{hearing_id}", response_model=HearingOut)
async def update_hearing(hearing_id: UUID, body: HearingUpdate, ctx: DiaryEditor) -> HearingOut:
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(422, "nothing to change")
    async with ctx.tx() as s:
        await _check_attendee(s, changes.get("attended_by_id"))
        if await hrepo.get_hearing(s, hearing_id) is None:
            raise HTTPException(404, "hearing not found")
        row = await hrepo.update_hearing(s, hearing_id, changes)
        if row is None:
            raise HTTPException(404, "hearing not found")
        await ctx.audit(
            s, "hearing.updated", "hearing", str(hearing_id), {"fields": sorted(changes)}
        )
    return HearingOut(**row)


# --- diary -------------------------------------------------------------------------------------


def _with_title(rows: list[dict]) -> list[dict]:  # type: ignore[type-arg]
    for r in rows:
        r["parties_title"] = parties_title(r["parties"])
    return rows


@router.get("/diary", response_model=DiaryOut)
async def diary(
    ctx: DiaryReader,
    today: Today,
    view: View = "today",
    start: date | None = None,
    end: date | None = None,
    advocate_id: UUID | None = None,
    court: Annotated[str | None, Query(max_length=200)] = None,
) -> DiaryOut:
    """Open cases with a next date in the window, grouped by date and then by court."""
    try:
        first, last = diary_window(view, today, start, end)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    async with ctx.tx() as s:
        rows = _with_title(await hrepo.diary_rows(s, first, last, advocate_id, court))
    return DiaryOut.model_validate(
        {"view": view, "start": first, "end": last, "total": len(rows), "days": group_days(rows)}
    )


@router.get("/diary/missing-next-date", response_model=list[MissingCase])
async def missing_next_date(ctx: DiaryReader, today: Today) -> list[MissingCase]:
    """Open cases with no next date, or whose next date has already passed (FR-DRY-05)."""
    async with ctx.tx() as s:
        rows = _with_title(await hrepo.missing_next_date(s, today))
    return [MissingCase(**r) for r in rows]
