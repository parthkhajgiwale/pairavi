from datetime import date
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from pairavi.cases.schemas import (
    CaseOut,
    MatterType,
    Opt40,
    Opt120,
    Req60,
    Req200,
    blank_to_none,
)


class EcourtsPreviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=100_000)


class EcourtsFields(BaseModel):
    cnr: str | None = None
    case_type: str | None = None
    case_no: str | None = None
    case_year: int | None = None
    court: str | None = None
    bench: str | None = None
    stage: str | None = None
    next_date: date | None = None
    petitioners: list[str] = []
    respondents: list[str] = []


class EcourtsExisting(BaseModel):
    case_id: UUID
    file_no: str | None
    matched_by: str  # "cnr" or "case_number"


class EcourtsPreviewOut(BaseModel):
    ok: bool  # False: nothing usable found (wrong page, or only part of it was copied)
    disposed: bool
    found: list[str]
    fields: EcourtsFields
    existing: EcourtsExisting | None
    ecourts_url: str


class EcourtsImportIn(BaseModel):
    """What the person confirmed (after checking and correcting the preview)."""

    model_config = ConfigDict(extra="forbid")

    cnr: str | None = None
    case_type: Req60 | None = None
    case_no: Opt40 | None = None
    case_year: int | None = Field(default=None, ge=1900, le=2200)
    court: Req200 | None = None
    bench: Opt120 | None = None
    stage: Opt120 | None = None
    next_date: date | None = None
    petitioners: list[Req200] = Field(default_factory=list, max_length=20)
    respondents: list[Req200] = Field(default_factory=list, max_length=20)
    matter_type: MatterType | None = None  # needed only when a new case is created

    @model_validator(mode="before")
    @classmethod
    def _blanks(cls, data: Any) -> Any:
        return blank_to_none(data)

    @field_validator("cnr")
    @classmethod
    def _cnr(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip().upper()
        if len(v) != 16 or not v.isalnum():
            raise ValueError("CNR must be 16 letters and digits")
        return v


class EcourtsImportOut(BaseModel):
    created: bool
    matched_by: str | None
    case: CaseOut
