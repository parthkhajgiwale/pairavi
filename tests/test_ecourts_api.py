"""eCourts paste import through the API (FR-CAS-04). Nothing here contacts eCourts."""

from typing import Any

from tests.conftest import Api
from tests.test_cases_api import make, set_code
from tests.test_ecourts import SAMPLE

PREVIEW = "/v1/cases/ecourts/preview"
IMPORT = "/v1/cases/ecourts/import"


async def preview(api: Api, h: dict[str, str], text: str = SAMPLE) -> dict[str, Any]:
    r = await api.client.post(PREVIEW, headers=h, json={"text": text})
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


async def do_import(
    api: Api, h: dict[str, str], fields: dict[str, Any], expect: int | None = None, **extra: Any
) -> dict[str, Any]:
    r = await api.client.post(IMPORT, headers=h, json={**fields, **extra})
    assert r.status_code == (expect or r.status_code), r.text
    out: dict[str, Any] = r.json()
    return out


async def case_count(api: Api, h: dict[str, str]) -> int:
    return len((await api.client.get("/v1/cases?limit=200", headers=h)).json())


async def test_preview_reads_the_page_and_saves_nothing(api: Api) -> None:
    _, h = await api.chamber("A", "a@a.in")
    p = await preview(api, h)
    assert p["ok"] is True and p["existing"] is None and p["disposed"] is False
    f = p["fields"]
    assert f["cnr"] == "MPIN010012342026" and f["case_type"] == "RCSA" and f["case_no"] == "45"
    assert f["next_date"] == "2027-01-15" and f["petitioners"] == ["Ramesh Verma", "Sita Verma"]
    assert p["ecourts_url"].startswith("https://")
    assert await case_count(api, h) == 0


async def test_import_creates_a_case_with_the_next_file_number(api: Api) -> None:
    _, h = await api.chamber("A", "a@a.in")
    await set_code(api, h, "AB")
    fields = (await preview(api, h))["fields"]
    r = await api.client.post(IMPORT, headers=h, json={**fields, "matter_type": "civil"})
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["created"] is True and out["matched_by"] is None
    c = out["case"]
    assert c["file_no"].startswith("AB/") and c["file_no"].endswith("/0001")
    assert (c["cnr"], c["case_type"], c["case_no"], c["case_year"]) == (
        "MPIN010012342026",
        "RCSA",
        "45",
        2026,
    )
    assert (c["stage"], c["next_date"], c["bench"]) == ("Evidence", "2027-01-15", "Court No. 3")
    assert [(p["side"], p["name"]) for p in c["parties"]] == [
        (1, "Ramesh Verma"), (1, "Sita Verma"), (2, "Suresh Patel"),
    ]  # fmt: skip


async def test_pasting_the_same_page_again_never_duplicates(api: Api) -> None:
    _, h = await api.chamber("A", "a@a.in")
    fields = {**(await preview(api, h))["fields"], "matter_type": "civil"}
    first = await do_import(api, h, fields, expect=201)
    p2 = await preview(api, h)
    assert p2["existing"] == {
        "case_id": first["case"]["id"], "file_no": first["case"]["file_no"], "matched_by": "cnr",
    }  # fmt: skip
    # the court moved the case on; the next paste updates it
    newer = SAMPLE.replace("15th January 2027", "03rd March 2027").replace("Evidence", "Arguments")
    f2 = {**(await preview(api, h, newer))["fields"], "matter_type": "civil"}
    r = await api.client.post(IMPORT, headers=h, json=f2)
    assert r.status_code == 200 and r.json()["created"] is False and r.json()["matched_by"] == "cnr"
    assert (r.json()["case"]["next_date"], r.json()["case"]["stage"]) == ("2027-03-03", "Arguments")
    assert await case_count(api, h) == 1


async def test_a_case_typed_in_by_hand_is_matched_and_gets_its_cnr(api: Api) -> None:
    _, h = await api.chamber("A", "a@a.in")
    mine = await make(
        api, h, court="Our own name for the court", case_type="rcsa", case_no="45", case_year=2026,
        parties=[{"side": 1, "name": "R. Verma (our spelling)"}, {"side": 2, "name": "S. Patel"}],
    )  # fmt: skip
    p = await preview(api, h)
    assert p["existing"]["case_id"] == mine["id"] and p["existing"]["matched_by"] == "case_number"
    out = await do_import(api, h, p["fields"], expect=200)
    assert out["created"] is False and out["matched_by"] == "case_number"
    c = out["case"]
    assert c["cnr"] == "MPIN010012342026" and c["next_date"] == "2027-01-15"
    assert c["court"] == "Our own name for the court"  # the office's own entries are kept
    assert [x["name"] for x in c["parties"]] == ["R. Verma (our spelling)", "S. Patel"]
    assert await case_count(api, h) == 1


async def test_same_number_in_another_court_is_a_different_case(api: Api) -> None:
    _, h = await api.chamber("A", "a@a.in")
    await make(api, h, case_type="RCSA", case_no="45", case_year=2026, cnr="MPIN019999992026")
    p = await preview(api, h)  # same type, number and year, but a different CNR
    assert p["existing"] is None
    out = await do_import(api, h, {**p["fields"], "matter_type": "civil"}, expect=201)
    assert out["created"] is True and await case_count(api, h) == 2


async def test_another_chambers_case_is_never_matched(api: Api) -> None:
    _, ha = await api.chamber("A", "a@a.in")
    _, hb = await api.chamber("B", "b@b.in")
    fields = {**(await preview(api, hb))["fields"], "matter_type": "civil"}
    await do_import(api, hb, fields, expect=201)
    assert (await preview(api, ha))["existing"] is None  # B's case is invisible to A
    mine = await do_import(api, ha, fields, expect=201)  # same CNR, own chamber: allowed
    assert mine["created"] is True
    assert await case_count(api, ha) == 1 and await case_count(api, hb) == 1


async def test_a_new_case_needs_the_details_the_page_cannot_give(api: Api) -> None:
    _, h = await api.chamber("A", "a@a.in")
    fields = (await preview(api, h))["fields"]
    r = await api.client.post(IMPORT, headers=h, json=fields)  # no matter_type
    assert r.status_code == 422 and "matter_type" in r.text
    r = await api.client.post(
        IMPORT, headers=h, json={**fields, "matter_type": "civil", "court": None}
    )
    assert r.status_code == 422 and "court" in r.text
    r = await api.client.post(
        IMPORT, headers=h,
        json={**fields, "matter_type": "civil", "petitioners": [], "respondents": []},
    )  # fmt: skip
    assert r.status_code == 422 and "party" in r.text
    assert await case_count(api, h) == 0


async def test_input_validation(api: Api) -> None:
    _, h = await api.chamber("A", "a@a.in")
    good = {**(await preview(api, h))["fields"], "matter_type": "civil"}
    bad = [
        {**good, "cnr": None, "case_no": None},  # nothing to identify the case by
        {**good, "cnr": "TOOSHORT"},
        {**good, "matter_type": "tax"},
        {**good, "case_year": 1800},
        {**good, "file_no": "AB/2026/0001"},  # clients never choose numbers
        {**good, "petitioners": ["x"] * 21},
    ]
    for payload in bad:
        assert (await api.client.post(IMPORT, headers=h, json=payload)).status_code == 422, payload
    for payload in ({"text": ""}, {"text": "x" * 100_001}, {}, {"text": "a", "extra": 1}):
        assert (await api.client.post(PREVIEW, headers=h, json=payload)).status_code == 422, payload


async def test_a_page_that_is_not_a_case_status_page(api: Api) -> None:
    _, h = await api.chamber("A", "a@a.in")
    p = await preview(api, h, "Welcome to the portal\nPlease enter the captcha\n")
    assert p["ok"] is False and p["existing"] is None and p["found"] == []


async def test_roles(api: Api) -> None:
    tid, ha = await api.chamber("A", "a@a.in")
    await api.add_user(ha, "clerk@a.in", "clerk")
    await api.add_user(ha, "typ@a.in", "typist")
    fields = {**(await preview(api, ha))["fields"], "matter_type": "civil"}
    clerk = await api.headers(tid, "clerk@a.in")
    assert (await api.client.post(PREVIEW, headers=clerk, json={"text": SAMPLE})).status_code == 200
    assert (await api.client.post(IMPORT, headers=clerk, json=fields)).status_code == 201
    typist = await api.headers(tid, "typ@a.in")
    assert (
        await api.client.post(PREVIEW, headers=typist, json={"text": SAMPLE})
    ).status_code == 403
    assert (await api.client.post(IMPORT, headers=typist, json=fields)).status_code == 403


async def test_audit_records_the_import_without_names(api: Api) -> None:
    _, h = await api.chamber("A", "a@a.in")
    fields = {**(await preview(api, h))["fields"], "matter_type": "civil"}
    await do_import(api, h, fields, expect=201)
    await do_import(api, h, fields, expect=200)
    events = [
        e
        for e in (await api.client.get("/v1/audit?limit=50", headers=h)).json()
        if e["action"] == "case.imported"
    ]
    assert [(e["detail"]["created"], e["detail"]["matched_by"]) for e in events] == [
        (False, "cnr"), (True, None),
    ]  # fmt: skip
    assert "Ramesh" not in str(events) and "MPIN" not in str(events)
