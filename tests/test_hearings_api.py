"""Hearing history and the after-court update (FR-CAS-06, FR-DRY-04)."""

from datetime import date
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pairavi.common.db import tenant_session
from tests.conftest import Api
from tests.test_cases_api import make

TODAY = date(2026, 12, 10)


async def hearing(
    api: Api, h: dict[str, str], case_id: str, expect: int = 201, **over: Any
) -> dict[str, Any]:
    r = await api.client.post(f"/v1/cases/{case_id}/hearings", headers=h, json=over)
    assert r.status_code == expect, r.text
    out: dict[str, Any] = r.json()
    return out


async def case_of(api: Api, h: dict[str, str], case_id: str) -> dict[str, Any]:
    out: dict[str, Any] = (await api.client.get(f"/v1/cases/{case_id}", headers=h)).json()
    return out


async def test_after_court_update_moves_the_case_forward(api: Api) -> None:
    api.set_today(TODAY)
    _, h = await api.chamber("A", "a@a.in")
    c = await make(api, h, stage="Issues", next_date="2026-12-10", next_purpose="Issues")
    hr = await hearing(
        api, h, c["id"], purpose="Issues", proceedings="Issues framed.",
        order_summary="Case adjourned for evidence.", next_date="2027-01-20",
        next_purpose="Plaintiff evidence", stage="Evidence",
    )  # fmt: skip
    assert hr["applied_to_case"] is True and hr["hearing_date"] == "2026-12-10"
    now = await case_of(api, h, c["id"])
    assert (now["next_date"], now["next_purpose"], now["stage"]) == (
        "2027-01-20", "Plaintiff evidence", "Evidence",
    )  # fmt: skip
    history = (await api.client.get(f"/v1/cases/{c['id']}/hearings", headers=h)).json()
    assert [x["proceedings"] for x in history] == ["Issues framed."]


async def test_hearing_date_defaults_to_today_in_india(api: Api) -> None:
    api.set_today(date(2026, 12, 11))
    _, h = await api.chamber("A", "a@a.in")
    c = await make(api, h)
    assert (await hearing(api, h, c["id"]))["hearing_date"] == "2026-12-11"


async def test_stage_is_kept_when_the_hearing_does_not_name_one(api: Api) -> None:
    api.set_today(TODAY)
    _, h = await api.chamber("A", "a@a.in")
    c = await make(api, h, stage="Arguments")
    await hearing(api, h, c["id"], next_date="2027-02-01")
    assert (await case_of(api, h, c["id"]))["stage"] == "Arguments"


async def test_rules(api: Api) -> None:
    api.set_today(TODAY)
    _, h = await api.chamber("A", "a@a.in")
    c = await make(api, h)
    await hearing(api, h, c["id"], expect=422, hearing_date="2026-12-11")  # not happened yet
    await hearing(api, h, c["id"], expect=422, hearing_date="2026-12-05", next_date="2026-12-01")
    await hearing(api, h, str(uuid4()), expect=404)
    await hearing(api, h, c["id"], expect=422, surprise="x")  # unknown fields refused
    await api.client.post(f"/v1/cases/{c['id']}/close", headers=h, json={"outcome": "dismissed"})
    await hearing(api, h, c["id"], expect=409)  # closed
    await api.client.post(f"/v1/cases/{c['id']}/reopen", headers=h)
    await hearing(api, h, c["id"])  # fine again
    same_day = await hearing(api, h, c["id"], hearing_date="2026-12-10", next_date="2026-12-10")
    assert same_day["next_date"] == "2026-12-10"  # a next date on the same day is allowed


async def test_an_older_hearing_does_not_overwrite_the_current_next_date(api: Api) -> None:
    api.set_today(TODAY)
    _, h = await api.chamber("A", "a@a.in")
    c = await make(api, h)
    await hearing(api, h, c["id"], next_date="2027-01-20", next_purpose="Evidence")
    old = await hearing(
        api, h, c["id"], hearing_date="2026-11-01", next_date="2026-11-20", next_purpose="Old"
    )
    assert old["applied_to_case"] is False  # completing the history, not moving the case
    now = await case_of(api, h, c["id"])
    assert (now["next_date"], now["next_purpose"]) == ("2027-01-20", "Evidence")
    history = (await api.client.get(f"/v1/cases/{c['id']}/hearings", headers=h)).json()
    assert [x["hearing_date"] for x in history] == ["2026-12-10", "2026-11-01"]  # newest first


async def test_newest_hearing_without_a_next_date_clears_it(api: Api) -> None:
    api.set_today(TODAY)
    _, h = await api.chamber("A", "a@a.in")
    c = await make(api, h, next_date="2026-12-10", next_purpose="Hearing")
    await hearing(api, h, c["id"], proceedings="Reserved for orders.")
    now = await case_of(api, h, c["id"])
    assert now["next_date"] is None and now["next_purpose"] is None  # shows up in the daily alert


async def test_attended_by_must_be_an_active_user_of_this_chamber(api: Api) -> None:
    api.set_today(TODAY)
    ta, ha = await api.chamber("A", "a@a.in")
    _, hb = await api.chamber("B", "b@b.in")
    other = (await api.client.get("/v1/users", headers=hb)).json()[0]["id"]
    gone = await api.add_user(ha, "gone@a.in", "advocate")
    await api.client.patch(f"/v1/users/{gone['id']}", headers=ha, json={"is_active": False})
    adv = await api.add_user(ha, "adv@a.in", "advocate")
    c = await make(api, ha)
    for bad in (other, gone["id"], str(uuid4())):
        await hearing(api, ha, c["id"], expect=422, attended_by_id=bad)
    ok = await hearing(api, ha, c["id"], attended_by_id=adv["id"])
    assert ok["attended_by_id"] == adv["id"]


async def test_correct_the_written_record(api: Api) -> None:
    api.set_today(TODAY)
    tid, h = await api.chamber("A", "a@a.in")
    c = await make(api, h)
    hr = await hearing(api, h, c["id"], proceedings="Typo here", next_date="2027-01-20")
    url = f"/v1/hearings/{hr['id']}"
    r = await api.client.patch(
        url, headers=h, json={"proceedings": "Fixed.", "purpose": "Evidence"}
    )
    assert r.status_code == 200
    assert (r.json()["proceedings"], r.json()["purpose"]) == ("Fixed.", "Evidence")
    assert r.json()["next_date"] == "2027-01-20" and r.json()["hearing_date"] == "2026-12-10"
    for payload in ({}, {"hearing_date": "2026-01-01"}, {"next_date": "2027-02-02"}):
        assert (await api.client.patch(url, headers=h, json=payload)).status_code == 422, payload
    assert (
        await api.client.patch(f"/v1/hearings/{uuid4()}", headers=h, json={"purpose": "x"})
    ).status_code == 404


async def test_roles(api: Api) -> None:
    api.set_today(TODAY)
    tid, ha = await api.chamber("A", "a@a.in")
    for email, role in (("clerk@a.in", "clerk"), ("adv@a.in", "advocate"), ("typ@a.in", "typist")):
        await api.add_user(ha, email, role)
    c = await make(api, ha)
    for email in ("clerk@a.in", "adv@a.in"):
        await hearing(api, await api.headers(tid, email), c["id"])
    typist = await api.headers(tid, "typ@a.in")
    await hearing(api, typist, c["id"], expect=403)
    first = (await api.client.get(f"/v1/cases/{c['id']}/hearings", headers=typist)).json()
    assert len(first) == 2  # a typist may read the history
    r = await api.client.patch(
        f"/v1/hearings/{first[0]['id']}", headers=typist, json={"purpose": "x"}
    )
    assert r.status_code == 403


async def test_blank_boxes_count_as_empty(api: Api) -> None:
    api.set_today(TODAY)
    _, h = await api.chamber("A", "a@a.in")
    c = await make(api, h)
    hr = await hearing(api, h, c["id"], purpose="", proceedings="  ", next_date="", stage="")
    assert hr["purpose"] is None and hr["proceedings"] is None and hr["next_date"] is None


async def test_no_hearing_data_crosses_chambers(api: Api) -> None:
    api.set_today(TODAY)
    _, ha = await api.chamber("A", "a@a.in")
    _, hb = await api.chamber("B", "b@b.in")
    cb = await make(api, hb)
    hr = await hearing(
        api, hb, cb["id"], proceedings="CANARY-B-PROCEEDINGS", next_date="2027-01-02"
    )
    assert (await api.client.get(f"/v1/cases/{cb['id']}/hearings", headers=ha)).status_code == 404
    await hearing(api, ha, cb["id"], expect=404)
    r = await api.client.patch(f"/v1/hearings/{hr['id']}", headers=ha, json={"purpose": "hacked"})
    assert r.status_code == 404
    mine = await make(api, ha)
    text_a = (await api.client.get(f"/v1/cases/{mine['id']}/hearings", headers=ha)).text
    assert "CANARY-B" not in text_a
    still = (await api.client.get(f"/v1/cases/{cb['id']}/hearings", headers=hb)).json()
    assert still[0]["purpose"] is None and still[0]["proceedings"] == "CANARY-B-PROCEEDINGS"


async def test_database_refuses_cross_chamber_hearings(
    api: Api, maker: async_sessionmaker[AsyncSession]
) -> None:
    api.set_today(TODAY)
    ta, _ = await api.chamber("A", "a@a.in")
    tb, hb = await api.chamber("B", "b@b.in")
    b_case = (await make(api, hb))["id"]
    b_user = (await api.client.get("/v1/users", headers=hb)).json()[0]["id"]
    for column, value in (("case_id", b_case), ("attended_by_id", b_user)):
        own_case = column == "attended_by_id"
        with pytest.raises(DBAPIError):
            async with tenant_session(maker, UUID(ta)) as s:
                if own_case:  # a real case of A, but an attendee from B
                    a_case = (
                        await s.execute(
                            text(
                                "INSERT INTO court_case (tenant_id, court, case_type, matter_type) "
                                "VALUES (:t, 'c', 't', 'civil') RETURNING id"
                            ),
                            {"t": UUID(ta)},
                        )
                    ).scalar_one()
                else:
                    a_case = UUID(b_case)
                att = UUID(value) if own_case else None
                await s.execute(
                    text(
                        "INSERT INTO hearing (tenant_id, case_id, hearing_date, attended_by_id) "
                        "VALUES (:t, :c, '2026-12-01', :u)"
                    ),
                    {"t": UUID(ta), "c": a_case, "u": att},
                )


async def test_audit_has_dates_and_ids_but_no_proceedings(api: Api) -> None:
    api.set_today(TODAY)
    _, h = await api.chamber("A", "a@a.in")
    c = await make(api, h)
    hr = await hearing(
        api, h, c["id"], proceedings="CANARY-PROCEEDINGS-TEXT", order_summary="CANARY-ORDER-TEXT",
        next_date="2027-01-20",
    )  # fmt: skip
    await api.client.patch(f"/v1/hearings/{hr['id']}", headers=h, json={"proceedings": "CANARY-2"})
    events = (await api.client.get("/v1/audit?limit=100", headers=h)).json()
    assert {"hearing.recorded", "hearing.updated"} <= {e["action"] for e in events}
    assert "CANARY" not in str(events)
    rec = next(e for e in events if e["action"] == "hearing.recorded")
    assert rec["detail"]["next_date"] == "2027-01-20" and rec["detail"]["applied_to_case"] is True
