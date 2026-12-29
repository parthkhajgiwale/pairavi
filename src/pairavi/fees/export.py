"""Excel export of the fee report and dues list (FR-FEE-03). PDF and Word follow with the
document builders (Module 3)."""

import io
from collections.abc import Sequence
from datetime import date
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

# Excel's way of writing Indian digit grouping: 1,25,000.00
INR_FORMAT = r"[>=10000000]##\,##\,##\,##0.00;[>=100000]##\,##\,##0.00;##,##0.00"


def _put(
    ws: Any, row: int, col: int, value: Any, *, money: bool = False, day: bool = False
) -> None:
    cell = ws.cell(row=row, column=col)
    cell.value = value
    if isinstance(value, str):
        # Text that starts with = + - @ must stay text, never become a formula.
        cell.data_type = "s"
    if money:
        cell.number_format = INR_FORMAT
    if day:
        cell.number_format = "DD/MM/YYYY"
    cell.alignment = Alignment(wrap_text=True, vertical="top")


def _sheet(
    wb: Workbook,
    title: str,
    headers: Sequence[str],
    rows: Sequence[Sequence[Any]],
    *,
    money_cols: Sequence[int],
    date_cols: Sequence[int],
    widths: Sequence[int],
) -> Any:
    ws = wb.create_sheet(title)
    for c, h in enumerate(headers, 1):
        _put(ws, 1, c, h)
        ws.cell(row=1, column=c).font = Font(bold=True)
    for r, row in enumerate(rows, 2):
        for c, value in enumerate(row, 1):
            _put(ws, r, c, value, money=c in money_cols, day=c in date_cols)
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    return ws


def build_xlsx(
    start: date, end: date, receipts: Sequence[dict[str, Any]], dues: Sequence[dict[str, Any]]
) -> bytes:
    wb = Workbook()
    default_sheet = wb.active
    if default_sheet is not None:
        wb.remove(default_sheet)
    rows = [
        [r["paid_on"], r["file_no"] or "", r["case_ref"], r["parties_title"], float(r["amount"]),
         r["mode_label"], r["reference"] or "", r["received_by_name"] or ""]
        for r in receipts
    ]  # fmt: skip
    ws = _sheet(
        wb, "Fees received",
        ["Date", "File no.", "Case", "Parties", "Amount (₹)", "Mode", "Reference", "Received by"],
        rows, money_cols=[5], date_cols=[1], widths=[12, 18, 18, 36, 16, 14, 18, 20],
    )  # fmt: skip
    total_row = len(rows) + 2
    _put(ws, total_row, 4, "Total")
    ws.cell(row=total_row, column=4).font = Font(bold=True)
    _put(ws, total_row, 5, float(sum(r["amount"] for r in receipts)), money=True)
    ws.cell(row=total_row, column=5).font = Font(bold=True)
    ws.cell(row=total_row + 1, column=1).value = f"{start:%d/%m/%Y} to {end:%d/%m/%Y}"

    due_rows = [
        [d["file_no"] or "", d["case_ref"], d["parties_title"], float(d["agreed_total"]),
         float(d["received"]), float(d["balance"])]
        for d in dues
    ]  # fmt: skip
    _sheet(
        wb, "Dues",
        ["File no.", "Case", "Parties", "Agreed fee (₹)", "Received (₹)", "Balance due (₹)"],
        due_rows, money_cols=[4, 5, 6], date_cols=[], widths=[18, 18, 36, 18, 18, 18],
    )  # fmt: skip
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
