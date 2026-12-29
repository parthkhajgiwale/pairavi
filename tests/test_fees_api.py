"""Fees: agreed total, instalments, balance, reports, dues and spoken entry (FR-FEE-01..05)."""

import io
from datetime import date
from typing import Any
from uuid import UUID, uuid4

import pytest
from openpyxl import load_workbook
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pairavi.common.db import tenant_session
from tests.conftest import Api
from tests.test_cases_api import YEAR, make, set_code

TODAY = date(2026, 12, 23)


async def pay(
    api: Api, h: dict[str, str], case_id: str, amount: Any, expect: int = 201, **over: Any
) -> dict[str, Any]:
    r = await api.client.post(
        f"/v1/cases/{case_id}/fees/payments", headers=h, json={"amount": amount, **over}
    )
    assert r.status_code == expect, r.text
    out: dict[str, Any] = r.json()
    return out


async def fees(api: Api, h: dict[str, str], case_id: str) -> dict[str, Any]:
    r = await api.client.get(f"/v1/cases/{case_id}/fees", headers=h)
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


async def agree(api: Api, h: dict[str, str], case_id: str, amount: Any) -> dict[str, Any]:
    r = await api.client.put(
        f"/v1/cases/{case_id}/fees/agreed-total", headers=h, json={"agreed_total": amount}
    )
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


# --- one case: total, instalments, balance (FR-FEE-01) ----------------------------------------


async def test_total_instalments_and_balance(api: Api) -> None:
    api.set_today(TODAY)
    _, h = await api.chamber("A", "a@a.in")
    c = await make(api, h)
    empty = await fees(api, h, c["id"])
    assert (empty["agreed_total"], empty["balance"], empty["received"]) == (None, None, 0)
    assert (empty["instalments"], empty["last_paid_on"], empty["payments"]) == (0, None, [])
    s = await agree(api, h, c["id"], 125000)
    assert (s["agreed_total"], s["agreed_total_display"], s["balance"]) == (
        125000,
        "₹ 1,25,000",
        125000,
    )
    await pay(api, h, c["id"], 25000, paid_on="2026-12-01", mode="cash")
    s = await pay(
        api, h, c["id"], 50000, paid_on="2026-12-10", mode="upi", reference="UPI-123", note="second"
    )
    assert (s["received"], s["balance"], s["instalments"]) == (75000, 50000, 2)
    assert (s["received_display"], s["balance_display"], s["last_paid_on"]) == (
        "₹ 75,000",
        "₹ 50,000",
        "2026-12-10",
    )
    assert [p["amount"] for p in s["payments"]] == [50000, 25000]  # newest first
    assert s["payments"][0]["mode_label"] == "UPI" and s["payments"][0]["reference"] == "UPI-123"
    s = await pay(api, h, c["id"], 60000)  # more than the balance: it shows as negative, not hidden
    assert s["balance"] == -10000 and s["balance_display"] == "₹ -10,000"
    s = await agree(api, h, c["id"], None)  # clearing the agreed total
    assert s["agreed_total"] is None and s["balance"] is None and s["received"] == 135000


async def test_amounts_can_have_paise(api: Api) -> None:
    api.set_today(TODAY)
    _, h = await api.chamber("A", "a@a.in")
    c = await make(api, h)
    s = await pay(api, h, c["id"], 1234.5)
    assert s["received"] == 1234.5 and s["received_display"] == "₹ 1,234.50"


async def test_defaults_and_who_received_it(api: Api) -> None:
    api.set_today(TODAY)
    tid, ha = await api.chamber("A", "a@a.in")
    clerk = await api.add_user(ha, "clerk@a.in", "advocate", name="Adv Receiver")
    c = await make(api, ha)
    p = (await pay(api, ha, c["id"], 100))["payments"][0]
    assert (p["paid_on"], p["mode"], p["received_by_name"]) == ("2026-12-23", "cash", "Admin A")
    p2 = (await pay(api, ha, c["id"], 100, received_by_id=clerk["id"]))["payments"][0]
    assert p2["received_by_name"] == "Adv Receiver"


async def test_validation(api: Api) -> None:
    api.set_today(TODAY)
    _, ha = await api.chamber("A", "a@a.in")
    _, hb = await api.chamber("B", "b@b.in")
    other = (await api.client.get("/v1/users", headers=hb)).json()[0]["id"]
    gone = await api.add_user(ha, "gone@a.in", "advocate")
    await api.client.patch(f"/v1/users/{gone['id']}", headers=ha, json={"is_active": False})
    c = await make(api, ha)
    bad: list[dict[str, Any]] = [
        {"amount": 0}, {"amount": -5}, {"amount": 1.234}, {"amount": "abc"},
        {"amount": 2_000_000_000}, {"amount": None}, {}, {"amount": 100, "mode": "bitcoin"},
        {"amount": 100, "paid_on": "2026-12-24"},  # tomorrow
        {"amount": 100, "deleted_at": "2026-01-01"},  # clients cannot set record fields
        {"amount": 100, "tenant_id": str(uuid4())},
        {"amount": 100, "reference": "x" * 81}, {"amount": 100, "note": "x" * 301},
    ]  # fmt: skip
    for payload in bad:
        r = await api.client.post(f"/v1/cases/{c['id']}/fees/payments", headers=ha, json=payload)
        assert r.status_code == 422, payload
    for who in (other, gone["id"], str(uuid4())):
        await pay(api, ha, c["id"], 100, expect=422, received_by_id=who)
    await pay(api, ha, str(uuid4()), 100, expect=404)
    assert (
        await api.client.put(
            f"/v1/cases/{c['id']}/fees/agreed-total", headers=ha, json={"agreed_total": -1}
        )
    ).status_code == 422
    assert (await fees(api, ha, c["id"]))["instalments"] == 0  # nothing leaked through
    blank = await pay(api, ha, c["id"], 100, reference="", note="  ", paid_on="")
    assert (
        blank["payments"][0]["reference"] is None
        and blank["payments"][0]["paid_on"] == "2026-12-23"
    )


# --- deleting a payment (FR-FEE-05) ------------------------------------------------------------


async def test_delete_needs_confirmation_and_the_record_is_kept(
    api: Api, maker: async_sessionmaker[AsyncSession]
) -> None:
    api.set_today(TODAY)
    tid, h = await api.chamber("A", "a@a.in")
    c = await make(api, h)
    await agree(api, h, c["id"], 10000)
    s = await pay(api, h, c["id"], 4000)
    pid = s["payments"][0]["id"]
    url = f"/v1/cases/{c['id']}/fees/payments/{pid}"
    r = await api.client.delete(url, headers=h)
    assert r.status_code == 428 and "confirm" in r.text
    assert (await fees(api, h, c["id"]))["received"] == 4000  # still counted
    r = await api.client.delete(url + "?confirm=true", headers=h)
    assert r.status_code == 200 and r.json()["received"] == 0 and r.json()["balance"] == 10000
    assert (await api.client.delete(url + "?confirm=true", headers=h)).status_code == 404
    other = await make(api, h, case_no="2")
    wrong = f"/v1/cases/{other['id']}/fees/payments/{pid}?confirm=true"
    assert (await api.client.delete(wrong, headers=h)).status_code == 404
    async with tenant_session(maker, UUID(tid)) as db:  # the record is still there, marked deleted
        row = (
            await db.execute(text("SELECT amount, deleted_at, deleted_by FROM fee_payment"))
        ).one()
    assert row.amount == 4000 and row.deleted_at is not None and row.deleted_by is not None


async def test_the_database_refuses_to_edit_or_remove_payments(
    api: Api, maker: async_sessionmaker[AsyncSession]
) -> None:
    api.set_today(TODAY)
    tid, h = await api.chamber("A", "a@a.in")
    c = await make(api, h)
    await pay(api, h, c["id"], 4000)
    for sql in (
        "UPDATE fee_payment SET amount = 1",
        "UPDATE fee_payment SET paid_on = '2020-01-01'",
        "UPDATE fee_payment SET case_id = case_id",
        "DELETE FROM fee_payment",
        "TRUNCATE fee_payment",
    ):
        with pytest.raises(DBAPIError):
            async with tenant_session(maker, UUID(tid)) as s:
                await s.execute(text(sql))
    async with tenant_session(maker, UUID(tid)) as s:  # marking deleted is the one allowed change
        await s.execute(text("UPDATE fee_payment SET deleted_at = now()"))


# --- who may see fees (FR-FEE-02) --------------------------------------------------------------


async def test_visibility(api: Api) -> None:
    api.set_today(TODAY)
    tid, ha = await api.chamber("A", "a@a.in")
    for email, role in (("adv@a.in", "advocate"), ("clerk@a.in", "clerk"), ("typ@a.in", "typist")):
        await api.add_user(ha, email, role)
    c = await make(api, ha)
    adv = await api.headers(tid, "adv@a.in")
    clerk = await api.headers(tid, "clerk@a.in")
    typist = await api.headers(tid, "typ@a.in")
    await pay(api, adv, c["id"], 100)  # advocates always
    reads = ("/v1/fees/report", "/v1/fees/dues", f"/v1/cases/{c['id']}/fees")

    async def statuses(h: dict[str, str]) -> list[int]:
        out = [(await api.client.get(p, headers=h)).status_code for p in reads]
        out.append(
            (
                await api.client.post(
                    f"/v1/cases/{c['id']}/fees/payments", headers=h, json={"amount": 5}
                )
            ).status_code
        )
        out.append(
            (await api.client.post("/v1/fees/parse", headers=h, json={"text": "x"})).status_code
        )
        return out

    assert await statuses(clerk) == [403] * 5  # off by default
    r = await api.client.put("/v1/office/profile", headers=ha, json={"clerks_can_see_fees": True})
    assert r.status_code == 200
    assert await statuses(clerk) == [200, 200, 200, 201, 200]  # clerks see and record when allowed
    await api.client.put("/v1/office/profile", headers=ha, json={"clerks_can_see_fees": False})
    assert await statuses(clerk) == [403] * 5
    await api.client.put("/v1/office/profile", headers=ha, json={"clerks_can_see_fees": True})
    assert await statuses(typist) == [403] * 5  # never for typists
    no_claim = {"Authorization": ha["Authorization"]}
    assert (await api.client.get("/v1/fees/report", headers=no_claim)).status_code == 403


# --- report and dues (FR-FEE-03) ---------------------------------------------------------------


async def seed_receipts(api: Api, h: dict[str, str]) -> dict[str, Any]:
    await set_code(api, h, "AB")
    a = await make(api, h, case_no="1")
    b = await make(
        api,
        h,
        case_no="2",
        parties=[{"side": 1, "name": "Anita Sharma"}, {"side": 2, "name": "Vikram Singh"}],
    )
    await pay(api, h, a["id"], 1000, paid_on="2026-12-01", mode="cash")
    await pay(api, h, a["id"], 2500, paid_on="2026-12-10", mode="upi", reference="UTR-9")
    await pay(api, h, b["id"], 5000, paid_on="2026-12-23", mode="cheque", reference="CHQ-77")
    await pay(api, h, b["id"], 700, paid_on="2026-11-30", mode="cash")  # last month
    summary = await pay(api, h, b["id"], 9999, paid_on="2026-12-05")  # entered by mistake
    gone = next(p["id"] for p in summary["payments"] if p["amount"] == 9999)
    await api.client.delete(f"/v1/cases/{b['id']}/fees/payments/{gone}?confirm=true", headers=h)
    return {"a": a, "b": b}


async def test_report_defaults_to_this_month_so_far(api: Api) -> None:
    api.set_today(TODAY)
    _, h = await api.chamber("A", "a@a.in")
    await seed_receipts(api, h)
    r = (await api.client.get("/v1/fees/report", headers=h)).json()
    assert (r["start"], r["end"], r["count"], r["total_received"], r["total_display"]) == (
        "2026-12-01", "2026-12-23", 3, 8500, "₹ 8,500",
    )  # fmt: skip
    assert r["by_mode"] == {"cash": 1000, "upi": 2500, "cheque": 5000}
    assert [x["paid_on"] for x in r["receipts"]] == ["2026-12-01", "2026-12-10", "2026-12-23"]
    last = r["receipts"][-1]
    assert (last["parties_title"], last["case_ref"], last["mode_label"]) == (
        "Anita Sharma Vs Vikram Singh",
        "RCS 2/2024",
        "Cheque",
    )
    assert last["reference"] == "CHQ-77" and last["received_by_name"] == "Admin A"
    assert last["file_no"].startswith("AB/")
    wide = (
        await api.client.get("/v1/fees/report?start=2026-11-01&end=2026-12-31", headers=h)
    ).json()
    assert wide["count"] == 4 and wide["total_received"] == 9200  # the deleted payment never counts


async def test_report_rejects_bad_ranges(api: Api) -> None:
    api.set_today(TODAY)
    _, h = await api.chamber("A", "a@a.in")
    for query in (
        "?start=2026-12-10&end=2026-12-01",
        "?start=2025-01-01&end=2026-12-01",
        "?format=pdf",
        "?format=csv",
    ):
        assert (await api.client.get(f"/v1/fees/report{query}", headers=h)).status_code == 422, (
            query
        )


async def test_excel_report(api: Api) -> None:
    api.set_today(TODAY)
    _, h = await api.chamber("A", "a@a.in")
    cases = await seed_receipts(api, h)
    await agree(api, h, cases["a"]["id"], 20000)
    r = await api.client.get("/v1/fees/report?format=xlsx", headers=h)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert 'filename="fees-2026-12-01-2026-12-23.xlsx"' in r.headers["content-disposition"]
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Fees received", "Dues"]
    ws = wb["Fees received"]
    assert [c.value for c in ws[1]][:5] == ["Date", "File no.", "Case", "Parties", "Amount (₹)"]
    amounts = [ws.cell(row=i, column=5).value for i in range(2, 5)]
    assert amounts == [1000, 2500, 5000] and ws.cell(row=5, column=5).value == 8500  # total row
    assert ws.cell(row=2, column=1).value.date() == date(2026, 12, 1)  # a real date, not text
    assert ws.cell(row=2, column=1).number_format == "DD/MM/YYYY"
    assert "##\\,##\\,##0.00" in ws.cell(row=2, column=5).number_format  # Indian grouping
    dues = wb["Dues"]
    assert [dues.cell(row=2, column=c).value for c in (4, 5, 6)] == [20000, 3500, 16500]


async def test_excel_cannot_be_used_to_inject_formulas(api: Api) -> None:
    api.set_today(TODAY)
    _, h = await api.chamber("A", "a@a.in")
    evil = '=HYPERLINK("http://evil.example","click")'
    c = await make(
        api, h, parties=[{"side": 1, "name": evil}, {"side": 2, "name": "+cmd|' /C calc'!A0"}]
    )
    await pay(api, h, c["id"], 100, reference="=1+1", received_by_id=None)
    wb = load_workbook(
        io.BytesIO((await api.client.get("/v1/fees/report?format=xlsx", headers=h)).content)
    )
    ws = wb["Fees received"]
    for col in (4, 7):  # parties, reference
        cell = ws.cell(row=2, column=col)
        assert cell.data_type == "s" and cell.value.startswith(("=", "+")), cell.value
    assert all(cell.data_type != "f" for row in ws.iter_rows() for cell in row)


async def test_dues(api: Api) -> None:
    api.set_today(TODAY)
    _, h = await api.chamber("A", "a@a.in")
    await set_code(api, h, "AB")
    c1, c2, c3, c4, c5 = [await make(api, h, case_no=str(n)) for n in range(1, 6)]
    for c, total in ((c1, 50000), (c2, 10000), (c3, 80000), (c5, 7000)):
        await agree(api, h, c["id"], total)
    await pay(api, h, c1["id"], 20000)
    await pay(api, h, c2["id"], 10000)  # paid in full
    wrong = (await pay(api, h, c3["id"], 30000))["payments"][0]["id"]  # entered by mistake
    await api.client.delete(f"/v1/cases/{c3['id']}/fees/payments/{wrong}?confirm=true", headers=h)
    await api.client.post(f"/v1/cases/{c5['id']}/close", headers=h, json={"outcome": "decreed"})
    d = (await api.client.get("/v1/fees/dues", headers=h)).json()
    assert [(x["file_no"][-4:], x["balance"]) for x in d["cases"]] == [
        ("0003", 80000),
        ("0001", 30000),
        ("0005", 7000),
    ]
    assert (d["count"], d["total_due"], d["total_display"]) == (
        3,
        117000,
        "₹ 1,17,000",
    )  # c2 and c4 are not due
    first = d["cases"][0]
    assert (first["agreed_total"], first["received"], first["balance_display"]) == (
        80000,
        0,
        "₹ 80,000",
    )
    assert (
        first["parties_title"] == "Ramesh Verma Vs Suresh Patel"
        and first["case_ref"] == "RCS 3/2024"
    )
    only_closed = (await api.client.get("/v1/fees/dues?status=closed", headers=h)).json()
    assert [x["status"] for x in only_closed["cases"]] == ["closed"]
    assert (await api.client.get("/v1/fees/dues?status=open", headers=h)).json()["count"] == 2
    assert (await api.client.get("/v1/fees/dues?status=archived", headers=h)).status_code == 422


# --- spoken entry: understand, show, confirm (FR-FEE-04) --------------------------------------


async def parse(api: Api, h: dict[str, str], said: str) -> dict[str, Any]:
    r = await api.client.post("/v1/fees/parse", headers=h, json={"text": said})
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


async def test_spoken_entry_proposes_and_saves_nothing(api: Api) -> None:
    api.set_today(TODAY)
    _, h = await api.chamber("A", "a@a.in")
    await set_code(api, h, "AB")
    c = await make(api, h)
    p = await parse(api, h, "फाइल 1 में आज 5000 फीस मिली UPI से")
    assert (p["intent"], p["ok"], p["saved"]) == ("add", True, False)
    assert p["case"]["id"] == c["id"] and p["case"]["file_no"] == c["file_no"]
    prop = p["proposal"]
    assert (prop["amount"], prop["amount_display"], prop["mode"], prop["paid_on"]) == (
        5000, "₹ 5,000", "upi", "2026-12-23",
    )  # fmt: skip
    assert (await fees(api, h, c["id"]))["instalments"] == 0  # nothing recorded until confirmed
    # the app confirms by recording the proposal as a normal payment
    done = await pay(
        api,
        h,
        p["case"]["id"],
        p["proposal"]["amount"],
        mode=p["proposal"]["mode"],
        paid_on=p["proposal"]["paid_on"],
    )
    assert done["received"] == 5000


async def test_spoken_entry_reports_problems_instead_of_guessing(api: Api) -> None:
    api.set_today(TODAY)
    _, h = await api.chamber("A", "a@a.in")
    await set_code(api, h, "AB")
    await make(api, h)
    none_found = await parse(api, h, "फाइल 99 में 5000 फीस मिली")
    assert none_found["ok"] is False and "no case found" in " ".join(none_found["problems"])
    no_amount = await parse(api, h, "फाइल 1 में आज फीस मिली")
    assert no_amount["ok"] is False and "no amount found" in no_amount["problems"]
    query = await parse(api, h, "फाइल 1 की फीस बताओ")
    assert (query["intent"], query["ok"], query["proposal"]) == ("query", True, None) and query[
        "case"
    ]
    other = await parse(api, h, "आज की पेशी")
    assert (other["intent"], other["ok"], other["case"]) == ("none", False, None)
    assert (
        await api.client.post("/v1/fees/parse", headers=h, json={"text": ""})
    ).status_code == 422
    assert (
        await api.client.post("/v1/fees/parse", headers=h, json={"text": "x" * 501})
    ).status_code == 422


async def test_a_bare_file_number_that_matches_two_years_must_be_made_specific(
    api: Api, maker: async_sessionmaker[AsyncSession]
) -> None:
    api.set_today(TODAY)
    tid, h = await api.chamber("A", "a@a.in")
    await set_code(api, h, "AB")
    await make(api, h)  # AB/<this year>/0001
    async with tenant_session(maker, UUID(tid)) as s:
        await s.execute(
            text(
                "INSERT INTO court_case (tenant_id, court, case_type, matter_type, file_no) "
                "VALUES (:t, 'old', 'RCS', 'civil', 'AB/2019/0001')"
            ),
            {"t": UUID(tid)},
        )
    vague = await parse(api, h, "फाइल 1 में 5000 फीस मिली")
    assert vague["ok"] is False and len(vague["candidates"]) == 2 and vague["case"] is None
    precise = await parse(api, h, f"फाइल {YEAR}/0001 में 5000 फीस मिली")
    assert precise["ok"] is True and precise["case"]["file_no"] == f"AB/{YEAR}/0001"


# --- isolation, safety, audit ------------------------------------------------------------------


async def test_no_fee_data_crosses_chambers(api: Api) -> None:
    api.set_today(TODAY)
    _, ha = await api.chamber("A", "a@a.in")
    _, hb = await api.chamber("B", "b@b.in")
    secret = await make(api, hb)
    await agree(api, hb, secret["id"], 99999)
    paid = (await pay(api, hb, secret["id"], 4321, reference="CANARY-B-REF", note="CANARY-B-NOTE"))[
        "payments"
    ][0]
    mine = await make(api, ha)
    await agree(api, ha, mine["id"], 1000)
    for path in ("/v1/fees/report", "/v1/fees/dues", f"/v1/cases/{mine['id']}/fees"):
        text_ = (await api.client.get(path, headers=ha)).text
        assert "CANARY-B" not in text_ and "4321" not in text_ and "99999" not in text_, path
    sid = secret["id"]
    assert (await api.client.get(f"/v1/cases/{sid}/fees", headers=ha)).status_code == 404
    await pay(api, ha, sid, 100, expect=404)
    assert (
        await api.client.put(
            f"/v1/cases/{sid}/fees/agreed-total", headers=ha, json={"agreed_total": 1}
        )
    ).status_code == 404
    assert (
        await api.client.delete(
            f"/v1/cases/{sid}/fees/payments/{paid['id']}?confirm=true", headers=ha
        )
    ).status_code == 404
    assert (await fees(api, hb, sid))["received"] == 4321  # untouched


async def test_database_refuses_cross_chamber_payments(
    api: Api, maker: async_sessionmaker[AsyncSession]
) -> None:
    api.set_today(TODAY)
    ta, _ = await api.chamber("A", "a@a.in")
    tb, hb = await api.chamber("B", "b@b.in")
    b_case = (await make(api, hb))["id"]
    b_user = (await api.client.get("/v1/users", headers=hb)).json()[0]["id"]
    async with tenant_session(maker, UUID(ta)) as s:
        a_case = (
            await s.execute(
                text(
                    "INSERT INTO court_case (tenant_id, court, case_type, matter_type) "
                    "VALUES (:t, 'c', 't', 'civil') RETURNING id"
                ),
                {"t": UUID(ta)},
            )
        ).scalar_one()
    for case_id, user_id in ((UUID(b_case), None), (a_case, UUID(b_user))):
        with pytest.raises(DBAPIError):
            async with tenant_session(maker, UUID(ta)) as s:
                await s.execute(
                    text(
                        "INSERT INTO fee_payment "
                        "(tenant_id, case_id, paid_on, amount, mode, received_by_id) "
                        "VALUES (:t, :c, '2026-12-01', 10, 'cash', :u)"
                    ),
                    {"t": UUID(ta), "c": case_id, "u": user_id},
                )


async def test_audit_records_money_events_without_client_text(api: Api) -> None:
    api.set_today(TODAY)
    _, h = await api.chamber("A", "a@a.in")
    c = await make(api, h)
    await agree(api, h, c["id"], 10000)
    s = await pay(
        api, h, c["id"], 2500, mode="upi", reference="CANARY-REF-TEXT", note="CANARY-NOTE-TEXT"
    )
    await api.client.delete(
        f"/v1/cases/{c['id']}/fees/payments/{s['payments'][0]['id']}?confirm=true", headers=h
    )
    events = (await api.client.get("/v1/audit?limit=100", headers=h)).json()
    assert {"fee.agreed_total_set", "fee.received", "fee.payment_deleted"} <= {
        e["action"] for e in events
    }
    assert "CANARY" not in str(events)
    received = next(e for e in events if e["action"] == "fee.received")
    assert received["detail"]["amount"] == "2500.00" and received["detail"]["mode"] == "upi"
    deleted = next(e for e in events if e["action"] == "fee.payment_deleted")
    assert deleted["detail"]["amount"] == "2500.00" and deleted["detail"]["paid_on"] == "2026-12-23"
