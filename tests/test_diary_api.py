"""Daily diary views and the missing-next-date list (FR-DRY-01, 05)."""

import asyncio
from datetime import date
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pairavi.common.db import tenant_session
from tests.conftest import Api
from tests.test_cases_api import make, set_code

WED = date(2026, 12, 23)
CIVIL, SESSIONS = "Civil Court Indore", "Sessions Court Indore"


async def diary(api: Api, h: dict[str, str], query: str = "") -> dict[str, Any]:
    r = await api.client.get(f"/v1/diary{query}", headers=h)
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


def listed(d: dict[str, Any]) -> list[str]:
    """Case numbers in the order the diary shows them."""
    return [c["case_no"] for day in d["days"] for court in day["courts"] for c in court["cases"]]


async def register(api: Api, h: dict[str, str]) -> dict[str, dict[str, Any]]:
    """Cases with next dates around Wednesday 23 December 2026."""
    await set_code(api, h, "AB")
    spec = {
        "A": ("2026-12-23", CIVIL), "B": ("2026-12-23", CIVIL), "C": ("2026-12-23", SESSIONS),
        "D": ("2026-12-24", CIVIL), "E": ("2026-12-29", CIVIL), "F": ("2026-12-30", CIVIL),
        "G": ("2026-12-31", CIVIL), "H": ("2027-01-05", CIVIL), "I": ("2026-12-22", CIVIL),
        "J": ("2026-12-23", CIVIL), "K": (None, CIVIL),
    }  # fmt: skip
    cases = {}
    for name, (nd, court) in spec.items():
        cases[name] = await make(
            api, h, case_no=name, court=court, next_date=nd, next_purpose=f"Purpose {name}",
            stage=f"Stage {name}",
        )  # fmt: skip
    await api.client.post(
        f"/v1/cases/{cases['J']['id']}/close", headers=h, json={"outcome": "withdrawn"}
    )
    return cases


async def test_views(api: Api) -> None:
    api.set_today(WED)
    _, h = await api.chamber("A", "a@a.in")
    await register(api, h)
    today = await diary(api, h)  # default view is today
    assert (today["view"], today["start"], today["end"], today["total"]) == (
        "today", "2026-12-23", "2026-12-23", 3,
    )  # fmt: skip
    assert listed(today) == ["A", "B", "C"]  # closed case J (same date) is not listed
    assert listed(await diary(api, h, "?view=tomorrow")) == ["D"]
    assert listed(await diary(api, h, "?view=week")) == ["A", "B", "C", "D", "E"]  # 23rd to 29th
    month = await diary(api, h, "?view=month")
    assert month["end"] == "2026-12-31" and listed(month) == ["A", "B", "C", "D", "E", "F", "G"]
    rng = await diary(api, h, "?view=range&start=2026-12-30&end=2027-01-05")
    assert listed(rng) == ["F", "G", "H"]


async def test_grouped_by_date_then_court_with_the_columns_the_diary_needs(api: Api) -> None:
    api.set_today(WED)
    _, h = await api.chamber("A", "a@a.in")
    adv = await api.add_user(h, "adv@a.in", "advocate", name="Adv One")
    cases = await register(api, h)
    await api.client.patch(
        f"/v1/cases/{cases['A']['id']}", headers=h, json={"handling_advocate_id": adv["id"]}
    )
    week = await diary(api, h, "?view=week")
    assert [d["date"] for d in week["days"]] == ["2026-12-23", "2026-12-24", "2026-12-29"]
    first = week["days"][0]
    assert [c["court"] for c in first["courts"]] == [CIVIL, SESSIONS]
    row = first["courts"][0]["cases"][0]
    assert row["case_no"] == "A" and row["file_no"] == cases["A"]["file_no"]
    assert row["parties_title"] == "Ramesh Verma Vs Suresh Patel"
    assert (row["stage"], row["purpose"], row["case_type"]) == ("Stage A", "Purpose A", "RCS")
    assert (row["advocate_id"], row["advocate_name"]) == (adv["id"], "Adv One")
    assert first["courts"][0]["cases"][1]["advocate_name"] is None


async def test_filters(api: Api) -> None:
    api.set_today(WED)
    _, h = await api.chamber("A", "a@a.in")
    adv = await api.add_user(h, "adv@a.in", "advocate")
    cases = await register(api, h)
    for name in ("A", "C"):
        await api.client.patch(
            f"/v1/cases/{cases[name]['id']}", headers=h, json={"handling_advocate_id": adv["id"]}
        )
    assert listed(await diary(api, h, f"?view=month&advocate_id={adv['id']}")) == ["A", "C"]
    assert listed(await diary(api, h, "?view=today&court=sessions")) == ["C"]
    assert listed(await diary(api, h, "?view=today&court=%25")) == []  # wildcards are literal


async def test_invalid_requests(api: Api) -> None:
    api.set_today(WED)
    _, h = await api.chamber("A", "a@a.in")
    for query in (
        "?view=range",
        "?view=range&start=2026-12-01",
        "?view=range&start=2026-12-10&end=2026-12-01",
        "?view=range&start=2026-01-01&end=2027-01-02",
        "?view=today&start=2026-12-01",
        "?view=yesterday",
        "?advocate_id=not-a-uuid",
    ):
        assert (await api.client.get(f"/v1/diary{query}", headers=h)).status_code == 422, query


async def test_missing_next_date_list(api: Api) -> None:
    api.set_today(WED)
    _, h = await api.chamber("A", "a@a.in")
    cases = await register(api, h)
    r = await api.client.get("/v1/diary/missing-next-date", headers=h)
    rows = {x["case_no"]: x for x in r.json()}
    assert set(rows) == {"I", "K"}  # past date and no date; not future, not today, not closed
    assert (rows["I"]["reason"], rows["I"]["next_date"]) == ("date_passed", "2026-12-22")
    assert (rows["K"]["reason"], rows["K"]["next_date"]) == ("no_next_date", None)
    assert rows["K"]["last_hearing_date"] is None and rows["I"]["parties_title"]
    assert [x["case_no"] for x in r.json()] == ["K", "I"]  # no date first
    # recording a hearing with a new date takes the case off the list; without one it stays
    await api.client.post(
        f"/v1/cases/{cases['I']['id']}/hearings",
        headers=h,
        json={"hearing_date": "2026-12-22", "next_date": "2027-02-01"},
    )
    await api.client.post(
        f"/v1/cases/{cases['K']['id']}/hearings", headers=h, json={"hearing_date": "2026-12-20"}
    )
    again = (await api.client.get("/v1/diary/missing-next-date", headers=h)).json()
    assert [(x["case_no"], x["last_hearing_date"]) for x in again] == [("K", "2026-12-20")]


async def test_a_date_that_is_today_is_not_missing_but_yesterday_is(api: Api) -> None:
    _, h = await api.chamber("A", "a@a.in")
    await make(api, h, case_no="X", next_date="2026-12-23")
    api.set_today(WED)
    assert (await api.client.get("/v1/diary/missing-next-date", headers=h)).json() == []
    api.set_today(date(2026, 12, 24))
    assert [
        x["case_no"]
        for x in (await api.client.get("/v1/diary/missing-next-date", headers=h)).json()
    ] == ["X"]


async def test_roles(api: Api) -> None:
    api.set_today(WED)
    tid, ha = await api.chamber("A", "a@a.in")
    await register(api, ha)
    await api.add_user(ha, "typ@a.in", "typist")
    typist = await api.headers(tid, "typ@a.in")
    assert listed(await diary(api, typist)) == ["A", "B", "C"]  # a typist may view the diary
    assert (await api.client.get("/v1/diary/missing-next-date", headers=typist)).status_code == 200
    no_claim = {"Authorization": typist["Authorization"]}
    assert (await api.client.get("/v1/diary", headers=no_claim)).status_code == 403
    assert (await api.client.get("/v1/diary")).status_code == 401


async def test_one_chamber_never_sees_anothers_diary(api: Api) -> None:
    api.set_today(WED)
    _, ha = await api.chamber("A", "a@a.in")
    _, hb = await api.chamber("B", "b@b.in")
    secret_parties = [{"side": 1, "name": "CANARY-B-PARTY"}, {"side": 2, "name": "x"}]
    await make(api, hb, case_no="CANARY-B-CASE", next_date="2026-12-23", parties=secret_parties)
    await make(api, ha, case_no="MINE", next_date="2026-12-23")
    for path in ("/v1/diary", "/v1/diary?view=month", "/v1/diary/missing-next-date"):
        assert "CANARY-B" not in (await api.client.get(path, headers=ha)).text, path
    assert listed(await diary(api, ha)) == ["MINE"]


async def test_a_month_diary_for_a_big_chamber_is_fast(
    api: Api, maker: async_sessionmaker[AsyncSession]
) -> None:
    """NFR-02: the diary for a month loads in under 1 second."""
    api.set_today(date(2026, 12, 1))
    tid, h = await api.chamber("A", "a@a.in")
    async with tenant_session(maker, UUID(tid)) as s:
        await s.execute(
            text(
                "INSERT INTO court_case (tenant_id, court, case_type, case_no, matter_type, "
                "file_no, next_date) SELECT CAST(:t AS uuid), 'Court ' || (g % 5), 'RCS', "
                "g::text, 'civil', 'AB/2026/' || lpad(g::text, 4, '0'), "
                "DATE '2026-12-01' + (g % 30) FROM generate_series(1, 1500) g"
            ),
            {"t": tid},
        )
        await s.execute(
            text(
                "INSERT INTO case_party (tenant_id, case_id, side, name) "
                "SELECT tenant_id, id, 1, 'Plaintiff ' || case_no FROM court_case"
            )
        )
    loop = asyncio.get_running_loop()
    start = loop.time()
    month = await diary(api, h, "?view=month")
    elapsed = loop.time() - start
    assert month["total"] == 1500 and len(month["days"]) == 30
    assert elapsed < 1.0, f"month diary took {elapsed:.2f}s"


@pytest.mark.parametrize("view", ["today", "tomorrow", "week", "month"])
async def test_empty_diary_is_fine(api: Api, view: str) -> None:
    api.set_today(WED)
    _, h = await api.chamber("A", "a@a.in")
    d = await diary(api, h, f"?view={view}")
    assert d["total"] == 0 and d["days"] == []
