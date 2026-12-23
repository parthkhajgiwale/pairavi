from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from pairavi.cases.fileno import clean_code

Line = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class ProfileUpdate(BaseModel):
    """Only the fields that are sent are changed."""

    model_config = ConfigDict(extra="forbid")

    office_code: str | None = None
    letterhead_left: Annotated[list[Line], Field(max_length=6)] | None = None
    letterhead_right: Annotated[list[Line], Field(max_length=6)] | None = None
    clerks_can_see_fees: bool | None = None

    @field_validator("office_code")
    @classmethod
    def _code(cls, v: str | None) -> str | None:
        return None if v is None else clean_code(v)


class ProfileOut(BaseModel):
    office_code: str | None
    letterhead_left: list[str]
    letterhead_right: list[str]
    clerks_can_see_fees: bool
    file_numbers_enabled: bool
    cases_numbered_now: int = 0  # how many existing cases were numbered by this change
