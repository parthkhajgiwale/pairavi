"""eCourts paste parser. Pure text in, fields out. All names and numbers are made up."""

import time
from datetime import date

import pytest

from pairavi.cases.ecourts import parse, parse_date

SAMPLE = """Case Details
Case Type : RCSA - Regular Civil Suit-Appeal
Filing Number : 120/2026   Filing Date : 05-02-2026
Registration Number : 45/2026   Registration Date : 10-02-2026
CNR Number : MPIN010012342026 (Note the CNR number for future reference)
Case Status
First Hearing Date : 15th March 2026
Next Hearing Date : 15th January 2027
Case Stage : Evidence
Court Number and Judge : 3-Civil Judge Junior Division, Indore
Petitioner and Advocate
1) Ramesh Verma
Advocate- A K Sharma
2) Sita Verma
Advocate- A K Sharma
Respondent and Advocate
1) Suresh Patel
Advocate- P R Joshi
Acts
Under Act(s) Under Section(s)
Specific Relief Act 34
"""

SAMPLE_HINDI = """मामले का प्रकार : आर.सी.एस.ए. - सिविल वाद
पंजीकरण संख्या : 45/2026
सीएनआर : MPIN010012342026
अगली सुनवाई की तारीख : 15-01-2027
मामले का चरण : साक्ष्य
न्यायालय संख्या और न्यायाधीश : 3-सिविल जज कनिष्ठ खंड
याचिकाकर्ता एवं अधिवक्ता
1) रमेश वर्मा
प्रतिवादी एवं अधिवक्ता
1) सुरेश पटेल
"""


def test_full_english_page() -> None:
    c = parse(SAMPLE)
    assert c.ok and not c.disposed
    assert c.cnr == "MPIN010012342026"
    assert (c.case_type, c.case_no, c.case_year) == ("RCSA", "45", 2026)
    assert c.court == "Civil Judge Junior Division, Indore" and c.bench == "Court No. 3"
    assert c.stage == "Evidence" and c.next_date == date(2027, 1, 15)
    assert c.petitioners == ["Ramesh Verma", "Sita Verma"]  # every party, advocates removed
    assert c.respondents == ["Suresh Patel"]
    assert {"cnr", "case_type", "next_date", "petitioners"} <= set(c.found)


def test_hindi_page() -> None:
    c = parse(SAMPLE_HINDI)
    assert c.ok
    assert c.cnr == "MPIN010012342026" and (c.case_no, c.case_year) == ("45", 2026)
    assert c.next_date == date(2027, 1, 15) and c.stage == "साक्ष्य"
    assert c.petitioners == ["रमेश वर्मा"] and c.respondents == ["सुरेश पटेल"]
    assert c.bench == "Court No. 3" and c.court == "सिविल जज कनिष्ठ खंड"


def test_decision_date_means_disposed() -> None:
    assert parse(SAMPLE + "Decision Date : 20th November 2026\n").disposed is True


def test_value_on_the_next_line() -> None:
    c = parse(
        "Case Stage\nArguments\nRegistration Number\n77/2025\nNext Hearing Date\n02-03-2027\n"
    )
    assert (c.stage, c.case_no, c.case_year, c.next_date) == (
        "Arguments",
        "77",
        2025,
        date(2027, 3, 2),
    )


def test_heading_without_value_does_not_hide_the_real_field() -> None:
    # "Case Status" is only a heading here; the stage is on the "Case Stage" line below it
    assert (
        parse("Case Status\nNext Hearing Date : 01-02-2027\nCase Stage : Evidence\n").stage
        == "Evidence"
    )


def test_cnr_is_taken_from_the_page_when_the_label_value_is_unusable() -> None:
    page = (
        "CNR Number : not available\n"
        "Something MPIN010012342026 elsewhere\n"
        "Registration Number : 5/2026\n"
    )
    assert parse(page).cnr == "MPIN010012342026"


def test_invalid_cnr_is_never_returned() -> None:
    c = parse("CNR Number : 12345\nRegistration Number : 5/2026\nNext Hearing Date : 01-02-2027\n")
    assert c.cnr is None and c.ok  # still usable through the case number


def test_nothing_useful_found() -> None:
    for junk in ("", "   \n\n  ", "hello world", "Just some unrelated text\nwith lines"):
        c = parse(junk)
        assert not c.ok and c.found == [] and c.petitioners == [] and c.cnr is None


def test_only_part_of_the_page_copied_is_not_ok() -> None:
    assert not parse("Case Type : RCSA - Regular Civil Suit\nCourt Number and Judge : 3-Court\n").ok


def test_party_limits_and_duplicates() -> None:
    many = "Petitioner and Advocate\n" + "\n".join(f"{i}) Person {i}" for i in range(1, 60))
    page = "Registration Number : 1/2026\n" + many + "\nRespondent and Advocate\n1) R\n2) R\n"
    c = parse(page)
    assert len(c.petitioners) == 20 and c.respondents == ["R"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("15-01-2027", date(2027, 1, 15)),
        ("15/01/2027", date(2027, 1, 15)),
        ("5.1.2027", date(2027, 1, 5)),
        ("15th January 2027", date(2027, 1, 15)),
        ("2nd Dec, 2026", None),  # abbreviated month names are not recognised
        ("2nd December, 2026", date(2026, 12, 2)),
        ("31-02-2027", None),
        ("soon", None),
        ("", None),
    ],
)
def test_parse_date(text: str, expected: date | None) -> None:
    assert parse_date(text) == expected


@pytest.mark.parametrize(
    "hostile",
    [
        "\n" * 100_000,
        " " * 100_000,
        ("Case Type :" + " " * 50 + "\n") * 2_000,
        ("x" * 100_000),
        "Petitioner and Advocate\n" + "1) A\n" * 20_000,
        ("Next Hearing Date : " + "9" * 300 + "\n") * 500,
        "\n".join(f"{i}) Registration Number" for i in range(20_000)),
    ],
)
def test_hostile_input_is_handled_quickly(hostile: str) -> None:
    start = time.perf_counter()
    parse(hostile)
    assert time.perf_counter() - start < 1.0
