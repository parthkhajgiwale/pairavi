"""eCourts paste import (FR-CAS-04). Pairavi reads what the user pastes; it never calls eCourts."""

from dataclasses import asdict
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.exc import IntegrityError

from pairavi.cases import ecourts
from pairavi.cases import repo as cases_repo
from pairavi.cases.ecourts_schemas import (
    EcourtsExisting,
    EcourtsFields,
    EcourtsImportIn,
    EcourtsImportOut,
    EcourtsPreviewIn,
    EcourtsPreviewOut,
)
from pairavi.cases.schemas import CaseOut
from pairavi.common.deps import Ctx, require
from pairavi.office import repo as office_repo

router = APIRouter(prefix="/v1")

CaseWriter = Annotated[Ctx, Depends(require("cases_write"))]


@router.post("/cases/ecourts/preview", response_model=EcourtsPreviewOut)
async def preview(body: EcourtsPreviewIn, ctx: CaseWriter) -> EcourtsPreviewOut:
    """Read the pasted page and say what it found and whether the case is already here.
    Nothing is saved."""
    parsed = ecourts.parse(body.text)
    existing = None
    if parsed.ok:
        async with ctx.tx() as s:
            row, how = await cases_repo.find_existing(
                s, parsed.cnr, parsed.case_type, parsed.case_no, parsed.case_year
            )
        if row and how:
            existing = EcourtsExisting(case_id=row["id"], file_no=row["file_no"], matched_by=how)
    fields = {k: v for k, v in asdict(parsed).items() if k not in ("disposed", "found", "ok")}
    return EcourtsPreviewOut(
        ok=parsed.ok,
        disposed=parsed.disposed,
        found=parsed.found,
        fields=EcourtsFields(**fields),
        existing=existing,
        ecourts_url=ecourts.CASE_STATUS_URL,
    )


@router.post("/cases/ecourts/import", response_model=EcourtsImportOut)
async def import_case(
    body: EcourtsImportIn, ctx: CaseWriter, response: Response
) -> EcourtsImportOut:
    """Create the case, or update the one that is already in the register (never a duplicate).

    An existing case keeps its own court name and parties; the import only fills in a missing
    CNR and brings the stage and next date up to date."""
    if not (body.cnr or body.case_no):
        raise HTTPException(422, "a CNR or a case number is required")
    tid = ctx.principal.tenant_id
    try:
        async with ctx.tx() as s:
            existing, how = await cases_repo.find_existing(
                s, body.cnr, body.case_type, body.case_no, body.case_year
            )
            if existing:
                changes: dict[str, object] = {}
                if body.cnr and not existing["cnr"]:
                    changes["cnr"] = body.cnr
                if body.stage:
                    changes["stage"] = body.stage
                if body.next_date:
                    changes["next_date"] = body.next_date
                if changes:
                    case = await cases_repo.update_case(s, tid, existing["id"], changes, None)
                else:
                    case = await cases_repo.get_case(s, existing["id"])
                created = False
            else:
                missing = [
                    name
                    for name, value in (
                        ("court", body.court),
                        ("case_type", body.case_type),
                        ("matter_type", body.matter_type),
                    )
                    if not value
                ]
                if missing:
                    raise HTTPException(
                        422, "to add a new case, also provide: " + ", ".join(missing)
                    )
                if not (body.petitioners or body.respondents):
                    raise HTTPException(422, "to add a new case, at least one party is required")
                parties = [{"side": 1, "name": n} for n in body.petitioners] + [
                    {"side": 2, "name": n} for n in body.respondents
                ]
                data = body.model_dump(exclude={"petitioners", "respondents"})
                profile = await office_repo.profile_or_defaults(s, tid)
                case = await cases_repo.create_case(
                    s, tid, ctx.principal.user_id, data, parties,
                    profile["office_code"], datetime.now(UTC),
                )  # fmt: skip
                created = True
            if case is None:
                raise HTTPException(404, "case not found")
            await ctx.audit(
                s, "case.imported", "case", str(case["id"]),
                {"source": "ecourts_paste", "created": created, "matched_by": how},
            )  # fmt: skip
    except IntegrityError:
        raise HTTPException(409, "this case conflicts with an existing one") from None
    if created:
        response.status_code = 201
    return EcourtsImportOut(created=created, matched_by=how, case=CaseOut(**case))
