"""Case register (FR-CAS-01, 02, 03, 09, 10)."""

from datetime import UTC, date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from pairavi.cases import repo
from pairavi.cases.fileno import IST, file_no_pattern
from pairavi.cases.schemas import CaseClose, CaseCreate, CaseOut, CaseUpdate
from pairavi.common.deps import Ctx, require
from pairavi.office import repo as office_repo
from pairavi.tenancy import repo as tenancy_repo

router = APIRouter(prefix="/v1")

CaseReader = Annotated[Ctx, Depends(require("cases_view"))]
CaseWriter = Annotated[Ctx, Depends(require("cases_write"))]


async def _check_advocate(s: AsyncSession, advocate_id: UUID | None) -> None:
    if advocate_id is None:
        return
    user = await tenancy_repo.get_user(s, advocate_id)  # row-level security: own chamber only
    if user is None or not user["is_active"] or user["role"] not in ("advocate", "chamber_admin"):
        raise HTTPException(422, "handling advocate must be an active advocate in this chamber")


@router.post("/cases", status_code=201, response_model=CaseOut)
async def create_case(body: CaseCreate, ctx: CaseWriter) -> CaseOut:
    tid = ctx.principal.tenant_id
    data = body.model_dump(exclude={"parties"})
    parties = [p.model_dump() for p in body.parties]
    try:
        async with ctx.tx() as s:
            await _check_advocate(s, body.handling_advocate_id)
            if body.cnr and await repo.cnr_in_use(s, body.cnr):
                raise HTTPException(409, "a case with this CNR already exists")
            profile = await office_repo.profile_or_defaults(s, tid)
            case = await repo.create_case(
                s, tid, ctx.principal.user_id, data, parties,
                profile["office_code"], datetime.now(UTC),
            )  # fmt: skip
            await ctx.audit(
                s, "case.created", "case", str(case["id"]), {"file_no": case["file_no"]}
            )
    except IntegrityError:
        raise HTTPException(409, "this case conflicts with an existing one") from None
    return CaseOut(**case)


@router.get("/cases", response_model=list[CaseOut])
async def list_cases(
    ctx: CaseReader,
    q: Annotated[str | None, Query(max_length=200)] = None,
    file_no: Annotated[str | None, Query(max_length=40)] = None,
    matter_type: str | None = None,
    stage: Annotated[str | None, Query(max_length=120)] = None,
    advocate_id: UUID | None = None,
    court: Annotated[str | None, Query(max_length=200)] = None,
    status: Annotated[str | None, Query(pattern="^(open|closed)$")] = None,
    next_from: date | None = None,
    next_to: date | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[CaseOut]:
    if file_no and file_no_pattern(file_no) is None:
        raise HTTPException(422, "file_no must look like 14, 2026/0014 or ABC/2026/0014")
    async with ctx.tx() as s:
        rows = await repo.list_cases(
            s, q=q, file_no=file_no, matter_type=matter_type, stage=stage,
            advocate_id=advocate_id, court=court, status=status, next_from=next_from,
            next_to=next_to, limit=limit, offset=offset,
        )  # fmt: skip
    return [CaseOut(**r) for r in rows]


@router.get("/cases/{case_id}", response_model=CaseOut)
async def get_case(case_id: UUID, ctx: CaseReader) -> CaseOut:
    async with ctx.tx() as s:
        case = await repo.get_case(s, case_id)
    if case is None:
        raise HTTPException(404, "case not found")
    return CaseOut(**case)


@router.patch("/cases/{case_id}", response_model=CaseOut)
async def update_case(case_id: UUID, body: CaseUpdate, ctx: CaseWriter) -> CaseOut:
    changes = body.model_dump(exclude_unset=True, exclude={"parties"})
    # Required columns cannot be cleared; optional ones can be set to null.
    for required in ("court", "case_type", "matter_type"):
        if required in changes and changes[required] is None:
            raise HTTPException(422, f"{required} cannot be empty")
    parties = [p.model_dump() for p in body.parties] if body.parties is not None else None
    try:
        async with ctx.tx() as s:
            await _check_advocate(s, changes.get("handling_advocate_id"))
            if changes.get("cnr") and await repo.cnr_in_use(s, changes["cnr"], except_id=case_id):
                raise HTTPException(409, "a case with this CNR already exists")
            case = await repo.update_case(s, ctx.principal.tenant_id, case_id, changes, parties)
            if case is None:
                raise HTTPException(404, "case not found")
            await ctx.audit(
                s, "case.updated", "case", str(case_id),
                {"fields": sorted([*changes, *(["parties"] if parties is not None else [])])},
            )  # fmt: skip
    except IntegrityError:
        raise HTTPException(409, "this change conflicts with an existing case") from None
    return CaseOut(**case)


@router.post("/cases/{case_id}/close", response_model=CaseOut)
async def close_case(case_id: UUID, body: CaseClose, ctx: CaseWriter) -> CaseOut:
    closed_on = body.closed_on or datetime.now(IST).date()
    async with ctx.tx() as s:
        case = await repo.get_case(s, case_id)
        if case is None:
            raise HTTPException(404, "case not found")
        if case["status"] == "closed":
            raise HTTPException(409, "the case is already closed")
        await repo.close_case(s, case_id, body.outcome, closed_on)
        await ctx.audit(s, "case.closed", "case", str(case_id), {"outcome": body.outcome})
        case = await repo.get_case(s, case_id)
    if case is None:
        raise HTTPException(404, "case not found")
    return CaseOut(**case)


@router.post("/cases/{case_id}/reopen", response_model=CaseOut)
async def reopen_case(case_id: UUID, ctx: CaseWriter) -> CaseOut:
    async with ctx.tx() as s:
        case = await repo.get_case(s, case_id)
        if case is None:
            raise HTTPException(404, "case not found")
        if case["status"] == "open":
            raise HTTPException(409, "the case is already open")
        await repo.reopen_case(s, case_id)
        await ctx.audit(s, "case.reopened", "case", str(case_id))
        case = await repo.get_case(s, case_id)
    if case is None:
        raise HTTPException(404, "case not found")
    return CaseOut(**case)
