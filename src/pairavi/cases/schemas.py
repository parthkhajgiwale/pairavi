from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

MatterType = Literal[
    "civil", "criminal", "revenue", "family", "consumer", "mact", "labour",
    "execution", "appeal", "revision",
]  # fmt: skip
LawRegime = Literal["ipc_crpc", "bns_bnss"]
Outcome = Literal[
    "allowed", "dismissed", "compromised", "withdrawn", "decreed", "acquitted", "convicted"
]  # fmt: skip


def _constrained(min_length: int, max_length: int) -> Any:
    return StringConstraints(strip_whitespace=True, min_length=min_length, max_length=max_length)


Req60 = Annotated[str, _constrained(1, 60)]
Req80 = Annotated[str, _constrained(1, 80)]
Req200 = Annotated[str, _constrained(1, 200)]
Opt40 = Annotated[str, _constrained(0, 40)]
Opt60 = Annotated[str, _constrained(0, 60)]
Opt120 = Annotated[str, _constrained(0, 120)]
Opt4000 = Annotated[str, _constrained(0, 4000)]


class PartyIn(BaseModel):
    """Side 1 is the plaintiff / applicant / petitioner / prosecution side; side 2 the opposite."""

    model_config = ConfigDict(extra="forbid")

    side: Literal[1, 2]
    name: Req200
    role_label: Opt60 | None = None


class PartyOut(BaseModel):
    side: int
    position: int
    name: str
    role_label: str | None


def blank_to_none(data: Any) -> Any:
    """Web forms send '' for empty boxes; treat that as 'not provided'."""
    if isinstance(data, dict):
        return {k: (None if isinstance(v, str) and not v.strip() else v) for k, v in data.items()}
    return data


class _CaseFields(BaseModel):
    model_config = ConfigDict(extra="forbid")  # file_no, status etc. can never be set by clients

    bench: Opt120 | None = None
    case_no: Opt40 | None = None
    case_year: int | None = Field(default=None, ge=1900, le=2200)
    cnr: str | None = None
    filing_date: date | None = None
    law_regime: LawRegime | None = None
    fir_no: Opt60 | None = None
    police_station: Opt120 | None = None
    our_side: Literal[1, 2] | None = None
    acts_sections: Annotated[list[Req80], Field(max_length=30)] | None = None
    stage: Opt120 | None = None
    next_date: date | None = None
    next_purpose: Opt120 | None = None
    handling_advocate_id: UUID | None = None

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


class CaseCreate(_CaseFields):
    court: Req200
    case_type: Req60
    matter_type: MatterType
    parties: Annotated[list[PartyIn], Field(min_length=1, max_length=40)]


class CaseUpdate(_CaseFields):
    """Only the fields that are sent are changed. Sending `parties` replaces the whole list."""

    court: Req200 | None = None
    case_type: Req60 | None = None
    matter_type: MatterType | None = None
    parties: Annotated[list[PartyIn], Field(min_length=1, max_length=40)] | None = None


class CaseClose(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outcome: Outcome
    closed_on: date | None = None


class CaseOut(BaseModel):
    id: UUID
    file_no: str | None
    court: str
    bench: str | None
    case_type: str
    case_no: str | None
    case_year: int | None
    cnr: str | None
    filing_date: date | None
    matter_type: str
    law_regime: str | None
    fir_no: str | None
    police_station: str | None
    our_side: int | None
    acts_sections: list[str]
    stage: str | None
    next_date: date | None
    next_purpose: str | None
    handling_advocate_id: UUID | None
    status: str
    outcome: str | None
    closed_on: date | None
    created_at: datetime
    updated_at: datetime
    parties: list[PartyOut]
