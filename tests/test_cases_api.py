"""Office profile, case register and file numbers through the API (FR-CAS-01..03, 09, 10)."""

import asyncio
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pairavi.cases import repo as cases_repo
from pairavi.cases.fileno import ist_year
from pairavi.common.db import tenant_session
from tests.conftest import Api

YEAR = ist_year(datetime.now(UTC))


def body(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "court": "Civil Judge Class II, Indore",
        "case_type": "RCS",
        "case_no": "700",
        "case_year": 2024,
        "matter_type": "civil",
        "parties": [
            {"side": 1, "name": "Ramesh Verma", "role_label": "plaintiff"},
            {"side": 2, "name": "Suresh Patel", "role_label": "defendant"},
        ],
    }
    base.update(over)
    return base


async def make(api: Api, h: dict[str, str], **over: Any) -> dict[str, Any]:
    r = await api.client.post("/v1/cases", headers=h, json=body(**over))
    assert r.status_code == 201, r.text
    out: dict[str, Any] = r.json()
    return out


async def set_code(api: Api, h: dict[str, str], code: str = "AB") -> dict[str, Any]:
    r = await api.client.put("/v1/office/profile", headers=h, json={"office_code": code})
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


# --- office profile ----------------------------------------------------------------------------


async def test_profile_defaults_and_update(api: Api) -> None:
    _, h = await api.chamber("A", "a@a.in")
    r = (await api.client.get("/v1/office/profile", headers=h)).json()
    assert r["office_code"] is None and r["file_numbers_enabled"] is False
    assert r["clerks_can_see_fees"] is False and r["letterhead_left"] == []
    r = await api.client.put(
        "/v1/office/profile",
        headers=h,
        json={
            "letterhead_left": ["D.B. Pathak", "Advocate"],
            "letterhead_right": ["Mob. 98xxxxxx"],
            "clerks_can_see_fees": True,
        },
    )
    assert r.status_code == 200 and r.json()["letterhead_left"] == ["D.B. Pathak", "Advocate"]
    again = (await api.client.get("/v1/office/profile", headers=h)).json()
    assert again["clerks_can_see_fees"] is True and again["office_code"] is None


async def test_office_code_is_validated_and_set_only_once(api: Api) -> None:
    _, h = await api.chamber("A", "a@a.in")
    for bad in ("A", "ABCDEFGHIJK", "AB-C", "AB C"):
        r = await api.client.put("/v1/office/profile", headers=h, json={"office_code": bad})
        assert r.status_code == 422, bad
    assert (await set_code(api, h, "dbp"))["office_code"] == "DBP"  # stored in capitals
    # same value again is fine, a different one is refused, and other fields still change
    assert (await set_code(api, h, "DBP"))["office_code"] == "DBP"
    r = await api.client.put("/v1/office/profile", headers=h, json={"office_code": "XYZ"})
    assert r.status_code == 409
    r = await api.client.put("/v1/office/profile", headers=h, json={"clerks_can_see_fees": True})
    assert r.status_code == 200 and r.json()["office_code"] == "DBP"


async def test_only_admin_changes_the_profile_but_everyone_can_read_it(api: Api) -> None:
    tid, ha = await api.chamber("A", "a@a.in")
    await api.add_user(ha, "clerk@a.in", "clerk")
    hc = await api.headers(tid, "clerk@a.in")
    r = await api.client.put("/v1/office/profile", headers=hc, json={"office_code": "AB"})
    assert r.status_code == 403
    assert (await api.client.get("/v1/office/profile", headers=hc)).status_code == 200


# --- file numbers ------------------------------------------------------------------------------


async def test_cases_before_the_code_have_no_number_then_get_numbered_in_order(api: Api) -> None:
    _, h = await api.chamber("A", "a@a.in")
    ids = [(await make(api, h, case_no=str(700 + i)))["id"] for i in range(3)]
    for i in ids:
        case = (await api.client.get(f"/v1/cases/{i}", headers=h)).json()
        assert case["file_no"] is None
    r = await set_code(api, h, "AB")
    assert r["cases_numbered_now"] == 3
    numbers = [(await api.client.get(f"/v1/cases/{i}", headers=h)).json()["file_no"] for i in ids]
    assert numbers == [f"AB/{YEAR}/000{n}" for n in (1, 2, 3)]  # creation order
    fourth = await make(api, h, case_no="999")
    assert fourth["file_no"] == f"AB/{YEAR}/0004"


async def test_file_numbers_are_unique_under_concurrent_creation(api: Api) -> None:
    _, h = await api.chamber("A", "a@a.in")
    await set_code(api, h)
    results = await asyncio.gather(
        *[api.client.post("/v1/cases", headers=h, json=body(case_no=str(i))) for i in range(15)]
    )
    assert [r.status_code for r in results] == [201] * 15
    assert {r.json()["file_no"] for r in results} == {f"AB/{YEAR}/{n:04d}" for n in range(1, 16)}


async def test_numbering_restarts_each_year_and_never_reuses(
    api: Api, maker: async_sessionmaker[AsyncSession]
) -> None:
    tid, _ = await api.chamber("A", "a@a.in")
    async with tenant_session(maker, UUID(tid)) as s:
        assert await cases_repo.next_file_number(s, UUID(tid), 2027) == 1
        assert await cases_repo.next_file_number(s, UUID(tid), 2027) == 2
        assert await cases_repo.next_file_number(s, UUID(tid), 2026) == 1
        assert await cases_repo.next_file_number(s, UUID(tid), 2027) == 3


async def test_two_chambers_have_independent_series(api: Api) -> None:
    _, ha = await api.chamber("A", "a@a.in")
    _, hb = await api.chamber("B", "b@b.in")
    await set_code(api, ha, "AB")
    await set_code(api, hb, "AB")  # the same code in another chamber is fine
    assert (await make(api, ha))["file_no"] == f"AB/{YEAR}/0001"
    assert (await make(api, hb))["file_no"] == f"AB/{YEAR}/0001"


async def test_clients_cannot_choose_numbers_or_status(api: Api) -> None:
    _, h = await api.chamber("A", "a@a.in")
    for field, value in (
        ("file_no", "AB/2026/0001"),
        ("status", "closed"),
        ("tenant_id", str(uuid4())),
    ):
        r = await api.client.post("/v1/cases", headers=h, json=body(**{field: value}))
        assert r.status_code == 422, field
    case = await make(api, h)
    r = await api.client.patch(f"/v1/cases/{case['id']}", headers=h, json={"file_no": "X"})
    assert r.status_code == 422


# --- creating and reading cases ----------------------------------------------------------------


async def test_full_case_record_roundtrip(api: Api) -> None:
    tid, h = await api.chamber("A", "a@a.in")
    adv = await api.add_user(h, "adv@a.in", "advocate")
    r = await api.client.post(
        "/v1/cases",
        headers=h,
        json=body(
            bench="Court No. 4",
            cnr="mpin010012342024",
            filing_date="2024-03-01",
            matter_type="criminal",
            law_regime="bns_bnss",
            fir_no="123/2024",
            police_station="Tukoganj",
            our_side=2,
            acts_sections=["BNS 318", "BNS 336"],
            stage="Evidence",
            next_date="2026-12-18",
            handling_advocate_id=adv["id"],
            parties=[
                {"side": 1, "name": "State of M.P.", "role_label": "complainant"},
                {"side": 2, "name": "Mohan Lal", "role_label": "accused"},
                {"side": 2, "name": "Sohan Lal", "role_label": "accused"},
            ],
        ),
    )
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["cnr"] == "MPIN010012342024"  # stored in capitals
    assert c["matter_type"] == "criminal" and c["law_regime"] == "bns_bnss"
    assert c["acts_sections"] == ["BNS 318", "BNS 336"]
    assert c["handling_advocate_id"] == adv["id"] and c["status"] == "open"
    assert [(p["side"], p["name"]) for p in c["parties"]] == [
        (1, "State of M.P."), (2, "Mohan Lal"), (2, "Sohan Lal"),
    ]  # fmt: skip
    same = (await api.client.get(f"/v1/cases/{c['id']}", headers=h)).json()
    assert same == c


async def test_validation(api: Api) -> None:
    _, h = await api.chamber("A", "a@a.in")
    bad = [
        body(parties=[]),
        body(parties=[{"side": 3, "name": "X"}]),
        body(parties=[{"side": 1, "name": ""}]),
        body(matter_type="tax"),
        body(cnr="SHORT"),
        body(case_year=1800),
        body(court=""),
        {k: v for k, v in body().items() if k != "case_type"},
    ]
    for payload in bad:
        r = await api.client.post("/v1/cases", headers=h, json=payload)
        assert r.status_code == 422, payload


async def test_blank_strings_count_as_not_provided(api: Api) -> None:
    _, h = await api.chamber("A", "a@a.in")
    c = await make(api, h, cnr="", stage="", bench="  ", next_date="")
    assert c["cnr"] is None and c["stage"] is None and c["bench"] is None and c["next_date"] is None


async def test_roles(api: Api) -> None:
    tid, ha = await api.chamber("A", "a@a.in")
    for email, role in (("adv@a.in", "advocate"), ("clerk@a.in", "clerk"), ("typ@a.in", "typist")):
        await api.add_user(ha, email, role)
    case = await make(api, ha)
    for email in ("adv@a.in", "clerk@a.in"):
        h = await api.headers(tid, email)
        assert (await api.client.post("/v1/cases", headers=h, json=body())).status_code == 201
    typist = await api.headers(tid, "typ@a.in")
    assert (await api.client.get("/v1/cases", headers=typist)).status_code == 200  # may read
    assert (await api.client.get(f"/v1/cases/{case['id']}", headers=typist)).status_code == 200
    assert (await api.client.post("/v1/cases", headers=typist, json=body())).status_code == 403
    r = await api.client.patch(f"/v1/cases/{case['id']}", headers=typist, json={"stage": "x"})
    assert r.status_code == 403
    r = await api.client.post(
        f"/v1/cases/{case['id']}/close", headers=typist, json={"outcome": "withdrawn"}
    )
    assert r.status_code == 403


async def test_handling_advocate_must_be_an_active_advocate_of_this_chamber(api: Api) -> None:
    ta, ha = await api.chamber("A", "a@a.in")
    _, hb = await api.chamber("B", "b@b.in")
    other = (await api.client.get("/v1/users", headers=hb)).json()[0]
    clerk = await api.add_user(ha, "clerk@a.in", "clerk")
    gone = await api.add_user(ha, "gone@a.in", "advocate")
    await api.client.patch(f"/v1/users/{gone['id']}", headers=ha, json={"is_active": False})
    for bad_id in (other["id"], clerk["id"], gone["id"], str(uuid4())):
        r = await api.client.post("/v1/cases", headers=ha, json=body(handling_advocate_id=bad_id))
        assert r.status_code == 422, bad_id


async def test_duplicate_cnr(api: Api) -> None:
    _, ha = await api.chamber("A", "a@a.in")
    _, hb = await api.chamber("B", "b@b.in")
    await make(api, ha, cnr="MPIN010012342024")
    r = await api.client.post("/v1/cases", headers=ha, json=body(cnr="MPIN010012342024"))
    assert r.status_code == 409
    await make(api, hb, cnr="MPIN010012342024")  # another chamber may hold the same CNR


# --- update, close, reopen ---------------------------------------------------------------------


async def test_update_changes_only_what_is_sent_and_replaces_parties(api: Api) -> None:
    _, h = await api.chamber("A", "a@a.in")
    c = await make(api, h, stage="Issues", next_date="2026-12-01")
    r = await api.client.patch(f"/v1/cases/{c['id']}", headers=h, json={"stage": "Evidence"})
    assert r.status_code == 200
    u = r.json()
    assert u["stage"] == "Evidence" and u["next_date"] == "2026-12-01" and u["court"] == c["court"]
    assert len(u["parties"]) == 2
    r = await api.client.patch(
        f"/v1/cases/{c['id']}",
        headers=h,
        json={"next_date": None, "parties": [{"side": 1, "name": "New Plaintiff"}]},
    )
    u = r.json()
    assert u["next_date"] is None and [p["name"] for p in u["parties"]] == ["New Plaintiff"]
    for payload in ({"court": None}, {"matter_type": None}, {"parties": []}, {"status": "closed"}):
        r = await api.client.patch(f"/v1/cases/{c['id']}", headers=h, json=payload)
        assert r.status_code == 422, payload


async def test_close_and_reopen(api: Api) -> None:
    _, h = await api.chamber("A", "a@a.in")
    c = await make(api, h, next_date="2026-12-20")
    url = f"/v1/cases/{c['id']}"
    assert (
        await api.client.post(f"{url}/close", headers=h, json={"outcome": "won"})
    ).status_code == 422
    assert (await api.client.post(f"{url}/close", headers=h, json={})).status_code == 422
    r = await api.client.post(
        f"{url}/close", headers=h, json={"outcome": "compromised", "closed_on": "2026-12-10"}
    )
    assert r.status_code == 200
    assert (r.json()["status"], r.json()["outcome"], r.json()["closed_on"]) == (
        "closed", "compromised", "2026-12-10",
    )  # fmt: skip
    assert (
        await api.client.post(f"{url}/close", headers=h, json={"outcome": "decreed"})
    ).status_code == 409
    closed = (await api.client.get("/v1/cases?status=closed", headers=h)).json()
    assert [x["id"] for x in closed] == [c["id"]]
    assert (await api.client.get("/v1/cases?status=open", headers=h)).json() == []
    r = await api.client.post(f"{url}/reopen", headers=h)
    assert (
        r.json()["status"] == "open"
        and r.json()["outcome"] is None
        and r.json()["closed_on"] is None
    )
    assert (await api.client.post(f"{url}/reopen", headers=h)).status_code == 409


# --- search and filters (FR-CAS-10) -----------------------------------------------------------


async def seed_register(api: Api, h: dict[str, str]) -> list[dict[str, Any]]:
    await set_code(api, h, "AB")
    return [
        await make(
            api,
            h,
            case_no="700",
            cnr="MPIN010012342024",
            stage="Evidence",
            next_date="2026-12-10",
        ),  # fmt: skip
        await make(
            api,
            h,
            case_no="800",
            court="District Court, Bhopal",
            matter_type="criminal",
            stage="Arguments",
            next_date="2026-12-20",
            parties=[{"side": 1, "name": "Anita Sharma"}, {"side": 2, "name": "Vikram Singh"}],
        ),  # fmt: skip
        await make(api, h, case_no="900", case_year=2023, matter_type="revenue"),
    ]


async def ids(api: Api, h: dict[str, str], query: str) -> list[str]:
    r = await api.client.get(f"/v1/cases{query}", headers=h)
    assert r.status_code == 200, r.text
    return [c["id"] for c in r.json()]


async def test_search_by_file_number_in_every_form(api: Api) -> None:
    _, h = await api.chamber("A", "a@a.in")
    c1, c2, c3 = await seed_register(api, h)
    assert await ids(api, h, f"?q=AB/{YEAR}/0002") == [c2["id"]]
    assert await ids(api, h, f"?q=ab-{YEAR}-2") == [c2["id"]]
    assert await ids(api, h, f"?q={YEAR}/0003") == [c3["id"]]
    assert await ids(api, h, f"?q={YEAR}%200003") == [c3["id"]]  # typed with a space
    assert c3["id"] in await ids(api, h, "?q=3")  # a bare digit also matches CNRs, etc.
    # the strict lookup ("open file 3") matches only the office file number
    assert await ids(api, h, "?file_no=3") == [c3["id"]]
    assert await ids(api, h, "?file_no=0001") == [c1["id"]]
    assert await ids(api, h, f"?file_no={YEAR}/0002") == [c2["id"]]
    assert await ids(api, h, f"?file_no=AB/{YEAR}/0002") == [c2["id"]]
    assert await ids(api, h, "?file_no=99") == []
    for bad in ("abc", "AB/26/1", "%25"):
        assert (await api.client.get(f"/v1/cases?file_no={bad}", headers=h)).status_code == 422, bad


async def test_search_by_cnr_case_number_party_court_and_year(api: Api) -> None:
    _, h = await api.chamber("A", "a@a.in")
    c1, c2, c3 = await seed_register(api, h)
    assert await ids(api, h, "?q=mpin010012342024") == [c1["id"]]
    assert await ids(api, h, "?q=800") == [c2["id"]]
    assert await ids(api, h, "?q=anita") == [c2["id"]]
    assert await ids(api, h, "?q=bhopal") == [c2["id"]]
    assert await ids(api, h, "?q=2023") == [c3["id"]]
    assert sorted(await ids(api, h, "?q=verma")) == sorted([c1["id"], c3["id"]])


async def test_every_word_must_match(api: Api) -> None:
    _, h = await api.chamber("A", "a@a.in")
    c1, c2, c3 = await seed_register(api, h)
    assert await ids(api, h, "?q=ramesh%20patel") == [c3["id"], c1["id"]] or set(
        await ids(api, h, "?q=ramesh%20patel")
    ) == {c1["id"], c3["id"]}
    assert await ids(api, h, "?q=ramesh%20vikram") == []  # no single case has both
    assert await ids(api, h, "?q=anita%20bhopal") == [c2["id"]]


async def test_search_text_is_never_treated_as_a_wildcard(api: Api) -> None:
    _, h = await api.chamber("A", "a@a.in")
    await seed_register(api, h)
    for q in ("%25", "_", "%25%25%25", "a_it%25"):
        assert await ids(api, h, f"?q={q}") == [], q


async def test_filters(api: Api) -> None:
    _, h = await api.chamber("A", "a@a.in")
    adv = await api.add_user(h, "adv@a.in", "advocate")
    c1, c2, c3 = await seed_register(api, h)
    await api.client.patch(
        f"/v1/cases/{c3['id']}", headers=h, json={"handling_advocate_id": adv["id"]}
    )
    assert await ids(api, h, "?matter_type=criminal") == [c2["id"]]
    assert await ids(api, h, "?stage=evid") == [c1["id"]]
    assert await ids(api, h, f"?advocate_id={adv['id']}") == [c3["id"]]
    assert await ids(api, h, "?court=bhopal") == [c2["id"]]
    assert await ids(api, h, "?next_from=2026-12-15") == [c2["id"]]
    assert await ids(api, h, "?next_to=2026-12-15") == [c1["id"]]
    assert await ids(api, h, "?next_from=2026-12-01&next_to=2026-12-31&matter_type=civil") == [
        c1["id"]
    ]
    assert len(await ids(api, h, "?limit=2")) == 2
    assert len(await ids(api, h, "?limit=2&offset=2")) == 1
    for bad in ("?limit=0", "?limit=500", "?offset=-1", "?status=archived"):
        assert (await api.client.get(f"/v1/cases{bad}", headers=h)).status_code == 422, bad


async def test_search_stays_fast_with_a_realistic_register(
    api: Api, maker: async_sessionmaker[AsyncSession]
) -> None:
    """FR-CAS: a case is found among ~1,500 in under 3 seconds."""
    tid, h = await api.chamber("A", "a@a.in")
    async with tenant_session(maker, UUID(tid)) as s:
        await s.execute(
            text(
                "INSERT INTO court_case "
                "(tenant_id, court, case_type, case_no, matter_type, file_no) "
                "SELECT CAST(:t AS uuid), 'Civil Court', 'RCS', (1000 + g)::text, 'civil', "
                "'AB/2026/' || lpad(g::text, 4, '0') FROM generate_series(1, 1500) g"
            ),
            {"t": tid},
        )
        await s.execute(
            text(
                "INSERT INTO case_party (tenant_id, case_id, side, name) "
                "SELECT tenant_id, id, 1, 'Plaintiff Zeta' || case_no FROM court_case"
            )
        )
    loop = asyncio.get_running_loop()
    for query in ("?q=zeta1217", "?q=plaintiff%20zeta2499", "?file_no=1500", "?q=AB/2026/0750"):
        start = loop.time()
        found = await ids(api, h, query)
        assert len(found) == 1, query
        assert loop.time() - start < 3, query
    assert len(await ids(api, h, "?limit=200")) == 200


# --- isolation, safety and audit ---------------------------------------------------------------


async def test_no_case_data_crosses_chambers_via_the_api(api: Api) -> None:
    _, ha = await api.chamber("A", "a@a.in")
    _, hb = await api.chamber("B", "b@b.in")
    secret = await make(
        api, hb, court="CANARY-B-COURT", stage="CANARY-B-STAGE",
        parties=[{"side": 1, "name": "CANARY-B-PARTY"}, {"side": 2, "name": "Other"}],
    )  # fmt: skip
    await set_code(api, hb, "BB")
    for path in ("/v1/cases", "/v1/cases?q=canary", "/v1/cases?stage=canary", "/v1/office/profile"):
        assert "CANARY-B" not in (await api.client.get(path, headers=ha)).text, path
    cid = secret["id"]
    assert (await api.client.get(f"/v1/cases/{cid}", headers=ha)).status_code == 404
    assert (
        await api.client.patch(f"/v1/cases/{cid}", headers=ha, json={"stage": "x"})
    ).status_code == 404
    assert (
        await api.client.post(f"/v1/cases/{cid}/close", headers=ha, json={"outcome": "allowed"})
    ).status_code == 404
    assert (await api.client.post(f"/v1/cases/{cid}/reopen", headers=ha)).status_code == 404
    still = (await api.client.get(f"/v1/cases/{cid}", headers=hb)).json()
    assert still["stage"] == "CANARY-B-STAGE" and still["status"] == "open"


async def test_database_refuses_cross_tenant_references(
    api: Api, maker: async_sessionmaker[AsyncSession]
) -> None:
    """Even buggy application code cannot link a case to another chamber's user or case."""
    ta, ha = await api.chamber("A", "a@a.in")
    tb, hb = await api.chamber("B", "b@b.in")
    b_user = (await api.client.get("/v1/users", headers=hb)).json()[0]["id"]
    b_case = (await make(api, hb))["id"]
    with pytest.raises(DBAPIError):
        async with tenant_session(maker, UUID(ta)) as s:
            await s.execute(
                text(
                    "INSERT INTO court_case (tenant_id, court, case_type, matter_type, "
                    "handling_advocate_id) VALUES (:t, 'c', 't', 'civil', :u)"
                ),
                {"t": UUID(ta), "u": UUID(b_user)},
            )
    with pytest.raises(DBAPIError):
        async with tenant_session(maker, UUID(ta)) as s:
            await s.execute(
                text(
                    "INSERT INTO case_party (tenant_id, case_id, side, name) "
                    "VALUES (:t, :c, 1, 'x')"
                ),
                {"t": UUID(ta), "c": UUID(b_case)},
            )


async def test_audit_records_case_actions_without_client_content(api: Api) -> None:
    _, h = await api.chamber("A", "a@a.in")
    await set_code(api, h, "AB")
    c = await make(
        api, h, parties=[{"side": 1, "name": "CANARY-PARTY-NAME"}, {"side": 2, "name": "Y"}]
    )
    await api.client.patch(f"/v1/cases/{c['id']}", headers=h, json={"stage": "CANARY-STAGE-TEXT"})
    await api.client.post(f"/v1/cases/{c['id']}/close", headers=h, json={"outcome": "decreed"})
    events = (await api.client.get("/v1/audit?limit=100", headers=h)).json()
    actions = [e["action"] for e in events]
    assert {"office.profile.updated", "case.created", "case.updated", "case.closed"} <= set(actions)
    dump = str(events)
    assert "CANARY-PARTY-NAME" not in dump and "CANARY-STAGE-TEXT" not in dump
    created = next(e for e in events if e["action"] == "case.created")
    assert created["entity_id"] == c["id"] and created["detail"]["file_no"] == c["file_no"]
