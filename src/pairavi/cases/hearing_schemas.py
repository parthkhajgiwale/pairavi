from datetime import date, datetime
from typing import Annotated, Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, model_validator

from pairavi.cases.schemas import Opt120, Opt4000, blank_to_none


class HearingCreate(BaseModel):
    """After-court update (FR-DRY-04). The newest hearing sets the case's next date."""

    model_config = ConfigDict(extra="forbid")

    hearing_date: date | None = None  # defaults to today (India)
    purpose: Opt120 | None = None
    proceedings: Opt4000 | None = None  # what happened
    order_summary: Opt4000 | None = None
    next_date: date | None = None
    next_purpose: Opt120 | None = None
    stage: Opt120 | None = None  # new stage of the case, if it changed
    attended_by_id: UUID | None = None

    @model_validator(mode="before")
    @classmethod
    def _blanks(cls, data: Any) -> Any:
        return blank_to_none(data)


class HearingUpdate(BaseModel):
    """Correct the written record. Dates cannot be changed after the fact."""

    model_config = ConfigDict(extra="forbid")

    purpose: Opt120 | None = None
    proceedings: Opt4000 | None = None
    order_summary: Opt4000 | None = None
    attended_by_id: UUID | None = None

    @model_validator(mode="before")
    @classmethod
    def _blanks(cls, data: Any) -> Any:
        return blank_to_none(data)


class HearingOut(BaseModel):
    id: UUID
    case_id: UUID
    hearing_date: date
    purpose: str | None
    proceedings: str | None
    order_summary: str | None
    next_date: date | None
    next_purpose: str | None
    attended_by_id: UUID | None
    created_at: datetime
    applied_to_case: bool = False  # True if this hearing set the case's next date


class DiaryCase(BaseModel):
    id: UUID
    file_no: str | None
    court: str
    bench: str | None
    case_type: str
    case_no: str | None
    case_year: int | None
    parties_title: str
    stage: str | None
    purpose: str | None
    advocate_id: UUID | None
    advocate_name: str | None


class DiaryCourt(BaseModel):
    court: str
    cases: list[DiaryCase]


class DiaryDay(BaseModel):
    date: date
    courts: list[DiaryCourt]


class DiaryOut(BaseModel):
    view: str
    start: date
    end: date
    total: int
    days: list[DiaryDay]


class MissingCase(DiaryCase):
    next_date: date | None
    last_hearing_date: date | None
    reason: Annotated[str, "no_next_date or date_passed"]
