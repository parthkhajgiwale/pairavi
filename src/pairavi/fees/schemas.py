from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from pairavi.cases.schemas import blank_to_none
from pairavi.fees.money import Money, PositiveMoney

Mode = Literal["cash", "upi", "cheque", "bank_transfer"]
MODE_LABEL = {"cash": "Cash", "upi": "UPI", "cheque": "Cheque", "bank_transfer": "Bank transfer"}

Ref80 = Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)]
Note300 = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]
AgreedMoney = Annotated[Decimal, Field(ge=0, le=Decimal("1000000000"))]


class AgreedIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agreed_total: AgreedMoney | None = None  # null clears it


class PaymentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    paid_on: date | None = None  # defaults to today (India)
    amount: PositiveMoney
    mode: Mode = "cash"
    reference: Ref80 | None = None  # cheque number, UPI reference, ...
    received_by_id: UUID | None = None  # defaults to the person recording it
    note: Note300 | None = None

    @model_validator(mode="before")
    @classmethod
    def _blanks(cls, data: Any) -> Any:
        return blank_to_none(data)


class PaymentOut(BaseModel):
    id: UUID
    case_id: UUID
    paid_on: date
    amount: Money
    amount_display: str
    mode: str
    mode_label: str
    reference: str | None
    received_by_id: UUID | None
    received_by_name: str | None
    note: str | None
    created_at: datetime


class FeeSummary(BaseModel):
    case_id: UUID
    file_no: str | None
    parties_title: str
    agreed_total: Money | None
    agreed_total_display: str | None
    received: Money
    received_display: str
    balance: Money | None  # agreed total minus received; null when no total was agreed
    balance_display: str | None
    instalments: int
    last_paid_on: date | None
    payments: list[PaymentOut]


class ReceiptRow(BaseModel):
    payment_id: UUID
    case_id: UUID
    file_no: str | None
    case_ref: str
    parties_title: str
    paid_on: date
    amount: Money
    amount_display: str
    mode: str
    mode_label: str
    reference: str | None
    received_by_name: str | None


class ReportOut(BaseModel):
    start: date
    end: date
    count: int
    total_received: Money
    total_display: str
    by_mode: dict[str, Money]
    receipts: list[ReceiptRow]


class DueRow(BaseModel):
    case_id: UUID
    file_no: str | None
    case_ref: str
    parties_title: str
    status: str
    agreed_total: Money
    received: Money
    balance: Money
    balance_display: str


class DuesOut(BaseModel):
    count: int
    total_due: Money
    total_display: str
    cases: list[DueRow]


class ParseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=500)


class ParsedCase(BaseModel):
    id: UUID
    file_no: str | None
    parties_title: str


class Proposal(BaseModel):
    amount: Money | None
    amount_display: str | None
    mode: str | None
    mode_label: str | None
    paid_on: date | None


class ParseOut(BaseModel):
    intent: Literal["add", "query", "none"]
    ok: bool  # true only when a payment can be proposed for exactly one case
    file_query: str | None
    proposal: Proposal | None
    case: ParsedCase | None
    candidates: list[ParsedCase]  # when the file number matches more than one case
    assumptions: list[str]
    problems: list[str]
    saved: Literal[False] = False  # parsing never saves anything
