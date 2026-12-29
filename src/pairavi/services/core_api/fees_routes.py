"""Fees: agreed total, instalments, balance, reports, dues and spoken fee entry (FR-FEE-01..05).

Who may see fees (FR-FEE-02): the office admin and advocates always; clerks only when the admin
has switched on "clerks may see fees" in the office profile; typists never.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.ext.asyncio import AsyncSession

from pairavi.cases import repo as cases_repo
from pairavi.cases.diary import parties_title
from pairavi.common.clock import today_ist
from pairavi.common.deps import ChamberCtx, Ctx
from pairavi.common.permissions import can
from pairavi.fees import export, parse, repo
from pairavi.fees.money import format_inr
from pairavi.fees.schemas import (
    MODE_LABEL,
    AgreedIn,
    DueRow,
    DuesOut,
    FeeSummary,
    ParsedCase,
    ParseIn,
    ParseOut,
    PaymentIn,
    PaymentOut,
    Proposal,
    ReceiptRow,
    ReportOut,
)
from pairavi.office import repo as office_repo
from pairavi.tenancy import repo as tenancy_repo

router = APIRouter(prefix="/v1")

Today = Annotated[date, Depends(today_ist)]
MAX_REPORT_DAYS = 366


async def fee_access(ctx: ChamberCtx) -> Ctx:
    if can(ctx.principal.role, "fees_view"):
        return ctx
    if ctx.principal.role == "clerk":
        async with ctx.tx() as s:
            profile = await office_repo.profile_or_defaults(s, ctx.principal.tenant_id)
        if profile["clerks_can_see_fees"]:
            return ctx
    raise HTTPException(403, "fees are visible only to the office admin and advocates")


FeeUser = Annotated[Ctx, Depends(fee_access)]


def case_ref(row: dict[str, Any]) -> str:
    number = f"{row.get('case_no') or ''}/{row.get('case_year') or ''}".strip("/")
    return f"{row['case_type']} {number}".strip()


def payment_out(p: dict[str, Any]) -> PaymentOut:
    return PaymentOut(
        **{k: p[k] for k in PaymentOut.model_fields if k in p},
        amount_display=format_inr(p["amount"]),
        mode_label=MODE_LABEL.get(p["mode"], p["mode"]),
    )


async def _summary(s: AsyncSession, case: dict[str, Any]) -> FeeSummary:
    payments = await repo.list_payments(s, case["id"])
    agreed = await repo.get_agreed(s, case["id"])
    received = sum((p["amount"] for p in payments), Decimal(0))
    balance = agreed - received if agreed is not None else None
    return FeeSummary(
        case_id=case["id"],
        file_no=case["file_no"],
        parties_title=parties_title(case["parties"]),
        agreed_total=agreed,
        agreed_total_display=format_inr(agreed) if agreed is not None else None,
        received=received,
        received_display=format_inr(received),
        balance=balance,
        balance_display=format_inr(balance) if balance is not None else None,
        instalments=len(payments),
        last_paid_on=payments[0]["paid_on"] if payments else None,
        payments=[payment_out(p) for p in payments],
    )


async def _case_or_404(s: AsyncSession, case_id: UUID) -> dict[str, Any]:
    case = await cases_repo.get_case(s, case_id)
    if case is None:
        raise HTTPException(404, "case not found")
    return case


async def _check_receiver(s: AsyncSession, user_id: UUID | None) -> None:
    if user_id is None:
        return
    user = await tenancy_repo.get_user(s, user_id)  # row-level security: own chamber only
    if user is None or not user["is_active"]:
        raise HTTPException(422, "received_by must be an active user of this chamber")


# --- one case ----------------------------------------------------------------------------------


@router.get("/cases/{case_id}/fees", response_model=FeeSummary)
async def get_fees(case_id: UUID, ctx: FeeUser) -> FeeSummary:
    async with ctx.tx() as s:
        return await _summary(s, await _case_or_404(s, case_id))


@router.put("/cases/{case_id}/fees/agreed-total", response_model=FeeSummary)
async def set_agreed_total(case_id: UUID, body: AgreedIn, ctx: FeeUser) -> FeeSummary:
    """The total fee agreed with the client. Optional; null clears it."""
    async with ctx.tx() as s:
        case = await _case_or_404(s, case_id)
        await repo.set_agreed(s, ctx.principal.tenant_id, case_id, body.agreed_total)
        await ctx.audit(
            s, "fee.agreed_total_set", "case", str(case_id),
            {"cleared": body.agreed_total is None},
        )  # fmt: skip
        return await _summary(s, case)


@router.post("/cases/{case_id}/fees/payments", status_code=201, response_model=FeeSummary)
async def add_payment(case_id: UUID, body: PaymentIn, ctx: FeeUser, today: Today) -> FeeSummary:
    paid_on = body.paid_on or today
    if paid_on > today:
        raise HTTPException(422, "the payment date is in the future")
    async with ctx.tx() as s:
        case = await _case_or_404(s, case_id)
        await _check_receiver(s, body.received_by_id)
        data = {
            **body.model_dump(),
            "paid_on": paid_on,
            "received_by_id": body.received_by_id or ctx.principal.user_id,
        }
        payment = await repo.add_payment(
            s, ctx.principal.tenant_id, case_id, ctx.principal.user_id, data
        )
        await ctx.audit(
            s, "fee.received", "case", str(case_id),
            {
                "payment_id": str(payment["id"]),
                "amount": str(payment["amount"]),
                "mode": payment["mode"],
                "paid_on": paid_on.isoformat(),
            },
        )  # fmt: skip
        return await _summary(s, case)


@router.delete("/cases/{case_id}/fees/payments/{payment_id}", response_model=FeeSummary)
async def delete_payment(
    case_id: UUID, payment_id: UUID, ctx: FeeUser, confirm: bool = False
) -> FeeSummary:
    """Mark a payment as deleted. It needs `confirm=true` (FR-FEE-05); the record is kept and the
    deletion is audited, but the payment no longer counts."""
    async with ctx.tx() as s:
        case = await _case_or_404(s, case_id)
        payment = await repo.get_payment(s, payment_id)
        if payment is None or payment["case_id"] != case_id or payment["deleted_at"] is not None:
            raise HTTPException(404, "payment not found")
        if not confirm:
            raise HTTPException(
                428, "this instalment will be deleted; repeat the request with confirm=true"
            )
        await repo.soft_delete(s, payment_id, ctx.principal.user_id)
        await ctx.audit(
            s, "fee.payment_deleted", "case", str(case_id),
            {
                "payment_id": str(payment_id),
                "amount": str(payment["amount"]),
                "paid_on": payment["paid_on"].isoformat(),
            },
        )  # fmt: skip
        return await _summary(s, case)


# --- the whole chamber -------------------------------------------------------------------------


def _month_start(today: date) -> date:
    return today.replace(day=1)


def _receipt_rows(rows: list[dict[str, Any]]) -> list[ReceiptRow]:
    return [
        ReceiptRow(
            payment_id=r["payment_id"],
            case_id=r["id"],
            file_no=r["file_no"],
            case_ref=case_ref(r),
            parties_title=parties_title(r["parties"]),
            paid_on=r["paid_on"],
            amount=r["amount"],
            amount_display=format_inr(r["amount"]),
            mode=r["mode"],
            mode_label=MODE_LABEL.get(r["mode"], r["mode"]),
            reference=r["reference"],
            received_by_name=r["received_by_name"],
        )
        for r in rows
    ]


def _due_rows(rows: list[dict[str, Any]]) -> list[DueRow]:
    return [
        DueRow(
            case_id=r["id"],
            file_no=r["file_no"],
            case_ref=case_ref(r),
            parties_title=parties_title(r["parties"]),
            status=r["status"],
            agreed_total=r["agreed_total"],
            received=r["received"],
            balance=r["balance"],
            balance_display=format_inr(r["balance"]),
        )
        for r in rows
    ]


@router.get("/fees/report", response_model=ReportOut)
async def report(
    ctx: FeeUser,
    today: Today,
    start: date | None = None,
    end: date | None = None,
    format: Annotated[str, Query(pattern="^(json|xlsx)$")] = "json",
) -> Any:
    """Fees received in a date range (default: this month so far). `format=xlsx` downloads an
    Excel file with the receipts and the dues list."""
    first, last = start or _month_start(today), end or today
    if last < first:
        raise HTTPException(422, "end cannot be before start")
    if (last - first).days >= MAX_REPORT_DAYS:
        raise HTTPException(422, f"a report can cover at most {MAX_REPORT_DAYS} days")
    async with ctx.tx() as s:
        rows = await repo.receipts(s, first, last)
        due = await repo.dues(s, None) if format == "xlsx" else []
    receipts = _receipt_rows(rows)
    if format == "xlsx":
        content = await run_in_threadpool(
            export.build_xlsx,
            first,
            last,
            [r.model_dump() for r in receipts],
            [d.model_dump() for d in _due_rows(due)],
        )
        return Response(
            content,
            media_type=export.XLSX_MEDIA_TYPE,
            headers={"content-disposition": f'attachment; filename="fees-{first}-{last}.xlsx"'},
        )
    total = sum((r.amount for r in receipts), Decimal(0))
    by_mode: dict[str, Decimal] = {}
    for r in receipts:
        by_mode[r.mode] = by_mode.get(r.mode, Decimal(0)) + r.amount
    return ReportOut(
        start=first, end=last, count=len(receipts), total_received=total,
        total_display=format_inr(total), by_mode=by_mode, receipts=receipts,
    )  # fmt: skip


@router.get("/fees/dues", response_model=DuesOut)
async def dues(
    ctx: FeeUser, status: Annotated[str | None, Query(pattern="^(open|closed)$")] = None
) -> DuesOut:
    """Cases with an agreed fee and a balance still to come, largest first."""
    async with ctx.tx() as s:
        rows = _due_rows(await repo.dues(s, status))
    total = sum((r.balance for r in rows), Decimal(0))
    return DuesOut(count=len(rows), total_due=total, total_display=format_inr(total), cases=rows)


# --- spoken fee entry --------------------------------------------------------------------------


@router.post("/fees/parse", response_model=ParseOut)
async def parse_command(body: ParseIn, ctx: FeeUser, today: Today) -> ParseOut:
    """Understand e.g. 'file 14, 5000 fee received by UPI today' and say what would be recorded.
    **Nothing is saved**; the person confirms, and the app then records the payment."""
    cmd = parse.parse_fee_command(body.text, today)
    problems = list(cmd.problems)
    case: ParsedCase | None = None
    candidates: list[ParsedCase] = []
    if cmd.file_query:
        async with ctx.tx() as s:
            rows = await cases_repo.list_cases(s, file_no=cmd.file_query, limit=6)
        found = [
            ParsedCase(id=r["id"], file_no=r["file_no"], parties_title=parties_title(r["parties"]))
            for r in rows
        ]
        if len(found) == 1:
            case = found[0]
        elif found:
            candidates = found
            problems.append("more than one file matches; say the year or the full file number")
        elif cmd.intent != "none":
            problems.append("no case found with that file number")
    proposal = None
    if cmd.intent == "add":
        proposal = Proposal(
            amount=cmd.amount,
            amount_display=format_inr(cmd.amount) if cmd.amount is not None else None,
            mode=cmd.mode,
            mode_label=MODE_LABEL.get(cmd.mode or "", None),
            paid_on=cmd.paid_on,
        )
    return ParseOut(
        intent=cmd.intent,
        ok=cmd.intent != "none" and not problems and case is not None,
        file_query=cmd.file_query,
        proposal=proposal,
        case=case,
        candidates=candidates,
        assumptions=cmd.assumptions,
        problems=problems,
    )
