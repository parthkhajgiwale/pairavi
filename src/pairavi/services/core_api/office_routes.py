"""Office profile: file-number code, letterhead, fee visibility (FR-ONB-02/03, FR-ADM-02)."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from pairavi.cases import repo as cases_repo
from pairavi.common.deps import ChamberCtx, Ctx, require
from pairavi.office import repo
from pairavi.office.schemas import ProfileOut, ProfileUpdate

router = APIRouter(prefix="/v1")

UserAdmin = Annotated[Ctx, Depends(require("manage_users"))]


def _out(row: dict, numbered: int = 0) -> ProfileOut:  # type: ignore[type-arg]
    return ProfileOut(
        office_code=row["office_code"],
        letterhead_left=list(row["letterhead_left"]),
        letterhead_right=list(row["letterhead_right"]),
        clerks_can_see_fees=row["clerks_can_see_fees"],
        file_numbers_enabled=bool(row["office_code"]),
        cases_numbered_now=numbered,
    )


@router.get("/office/profile", response_model=ProfileOut)
async def get_profile(ctx: ChamberCtx) -> ProfileOut:
    async with ctx.tx() as s:
        return _out(await repo.profile_or_defaults(s, ctx.principal.tenant_id))


@router.put("/office/profile", response_model=ProfileOut)
async def update_profile(body: ProfileUpdate, ctx: UserAdmin) -> ProfileOut:
    """Partial update. The office code can be set once; after that only Tanat support can change
    it (it would renumber the register). Setting it numbers all existing cases in the order
    they were created."""
    tid = ctx.principal.tenant_id
    changes = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    async with ctx.tx() as s:
        current = await repo.get_profile(s, tid, lock=True)
        new = {**(current or repo.DEFAULTS), **changes}
        had_code = bool(current and current["office_code"])
        if had_code and changes.get("office_code") not in (None, current["office_code"]):  # type: ignore[index]
            raise HTTPException(
                409, "the office code is already set; contact Tanat support to change it"
            )
        await repo.save_profile(s, tid, new)
        numbered = 0
        if new["office_code"] and not had_code:
            numbered = await cases_repo.backfill_file_numbers(s, tid, new["office_code"])
        await ctx.audit(
            s, "office.profile.updated", "tenant_profile", str(tid),
            {"fields": sorted(changes), "cases_numbered": numbered},
        )  # fmt: skip
    return _out(new, numbered)
