"""Read a pasted eCourts 'Case Status' page into case-register fields (FR-CAS-04).

Pairavi never queries eCourts and never touches its CAPTCHA. Someone opens the official page,
types the CAPTCHA there, copies the result page and pastes it here. This module only reads
that pasted text. Ported from the Pairavi 1.2 prototype, with three changes: it reads line by
line with hard size limits (a hostile paste cannot make it slow), it keeps every party instead
of only the first, and it never returns a CNR that is not a valid 16-character number.
"""

import re
from dataclasses import dataclass, field
from datetime import date

CASE_STATUS_URL = "https://services.ecourts.gov.in/ecourtindia_v6/"

MAX_TEXT_CHARS = 100_000
MAX_LINES = 3_000
MAX_LINE_CHARS = 400
MAX_PARTIES = 20

CNR_RE = re.compile(r"\b([A-Z]{4}\d{12})\b")
MONTHS = {
    m: i
    for i, m in enumerate(
        ["january", "february", "march", "april", "may", "june", "july", "august",
         "september", "october", "november", "december"],
        1,
    )
}  # fmt: skip

# Label on the eCourts page (English or Hindi view) -> field
LABELS: dict[str, list[str]] = {
    "case_type": [r"case\s*type", r"मामले का प्रकार", r"प्रकरण का प्रकार"],
    "filing": [r"filing\s*number", r"फाइलिंग\s*(?:नंबर|संख्या)"],
    "registration": [r"registration\s*number", r"पंजीकरण\s*(?:नंबर|संख्या)"],
    "cnr": [r"cnr\s*number", r"सीएनआर"],
    "first_date": [r"first\s*hearing\s*date", r"पहली सुनवाई"],
    "next_date": [
        r"next\s*hearing\s*date",
        r"next\s*date",
        r"अगली सुनवाई(?:\s*की)?\s*(?:तारीख|तिथि)",
    ],
    "decision_date": [r"decision\s*date", r"निर्णय\s*(?:की\s*)?(?:तारीख|तिथि)"],
    "stage": [
        r"case\s*stage",
        r"stage\s*of\s*case",
        r"case\s*status",
        r"मामले का चरण",
        r"प्रक्रम",
    ],
    "court": [r"court\s*number\s*and\s*judge", r"न्यायालय\s*(?:संख्या|नंबर)\s*और\s*न्यायाधीश"],
    "petitioner": [r"petitioner\s*and\s*advocate", r"याचिकाकर्ता\s*(?:एवं|और)\s*अधिवक्ता"],
    "respondent": [r"respondent\s*and\s*advocate", r"प्रतिवादी\s*(?:एवं|और)\s*अधिवक्ता"],
}
_LABEL_RES = {
    field_name: [re.compile(rf"^(?:{p})\s*[:\-]?\s*(.*)$", re.I) for p in pats]
    for field_name, pats in LABELS.items()
}
# Section headings that end a party list.
_STOP_RE = re.compile(
    r"^(?:acts?\b|under\s+act|fir\s+details|case\s+history|interim\s+orders?|orders?\b|"
    r"connected\s+cases?|subordinate\s+court|process\s+id|business\s+on\s+date|"
    r"history\s+of\s+case\s+hearing)",
    re.I,
)
_NUMBERED = re.compile(r"^\s*\d+\s*\)\s*")
_ADVOCATE_SPLIT = re.compile(r"\s+(?:advocate|अधिवक्ता)\s*[-:]", re.I)


@dataclass
class EcourtsCase:
    cnr: str | None = None
    case_type: str | None = None
    case_no: str | None = None
    case_year: int | None = None
    court: str | None = None
    bench: str | None = None
    stage: str | None = None
    next_date: date | None = None
    petitioners: list[str] = field(default_factory=list)
    respondents: list[str] = field(default_factory=list)
    disposed: bool = False
    found: list[str] = field(default_factory=list)
    ok: bool = False


def parse_date(value: str) -> date | None:
    v = (value or "").strip()[:80]
    m = re.search(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", v)
    if m:
        d, mo, y = map(int, m.groups())
        try:
            return date(y, mo, d)
        except ValueError:
            return None
    m = re.search(r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]+)\s*,?\s*(\d{4})", v)
    if m and m.group(2).lower() in MONTHS:
        try:
            return date(int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1)))
        except ValueError:
            return None
    return None


def _clean_lines(text: str) -> list[str]:
    lines: list[str] = []
    for raw in (text or "")[:MAX_TEXT_CHARS].replace("\r", "").split("\n"):
        line = re.sub(r"[ \t\u00a0]+", " ", raw[:MAX_LINE_CHARS]).strip()
        if line:
            lines.append(line)
            if len(lines) >= MAX_LINES:
                break
    return lines


def _match_label(line: str, field_name: str) -> re.Match[str] | None:
    for rx in _LABEL_RES[field_name]:
        m = rx.match(line)
        if m:
            return m
    return None


def _is_any_label(line: str) -> bool:
    return any(_match_label(line, f) for f in LABELS) or bool(_STOP_RE.match(line))


def _value(lines: list[str], field_name: str) -> str:
    for i, line in enumerate(lines):
        m = _match_label(line, field_name)
        if m:
            v = m.group(1).strip(" :\t")
            if not v and i + 1 < len(lines) and not _is_any_label(lines[i + 1]):
                v = lines[i + 1].strip(" :\t")  # value on the next line
            if v:  # an empty heading (e.g. "Case Status") must not hide the real label further down
                return v[:300]
    return ""


def _party_name(entry: str) -> str:
    entry = _NUMBERED.sub("", entry)
    entry = _ADVOCATE_SPLIT.split(entry)[0]
    return entry.strip(" ,.-")[:200]


def _parties(lines: list[str], field_name: str) -> list[str]:
    for i, line in enumerate(lines):
        m = _match_label(line, field_name)
        if not m:
            continue
        entries: list[str] = []
        first = m.group(1).strip(" :\t")
        if first:
            entries.append(first)
        for nxt in lines[i + 1 : i + 41]:
            if _is_any_label(nxt):
                break
            if _NUMBERED.match(nxt) or not entries:
                entries.append(nxt)
            else:
                entries[-1] += " " + nxt  # "Advocate- NAME" printed on its own line
        names: list[str] = []
        for e in entries:
            name = _party_name(e)
            if name and name not in names:
                names.append(name)
        if names:
            return names[:MAX_PARTIES]
    return []


def parse(text: str) -> EcourtsCase:
    """Fields for the case register from pasted eCourts text. Unknown fields stay empty."""
    lines = _clean_lines(text)
    raw = {f: _value(lines, f) for f in LABELS if f not in ("petitioner", "respondent")}

    cnr = re.sub(r"[^A-Z0-9]", "", raw["cnr"].upper())
    if len(cnr) != 16:
        body = CNR_RE.search("\n".join(lines).upper())
        cnr = body.group(1) if body else ""

    registration = raw["registration"] or raw["filing"]
    case_no, case_year = None, None
    m = re.search(r"(\d{1,10})\s*/\s*(\d{4})", registration)
    if m:
        case_no, case_year = m.group(1), int(m.group(2))

    court_raw = raw["court"]
    bench = None
    mc = re.match(r"^\s*(\d+)\s*-\s*(.+)$", court_raw)
    court = court_raw
    if mc:
        bench, court = f"Court No. {mc.group(1)}", mc.group(2).strip()

    next_date = parse_date(raw["next_date"])
    out = EcourtsCase(
        cnr=cnr or None,
        case_type=re.sub(r"\s*-\s*.*$", "", raw["case_type"]).strip()[:60] or None,
        case_no=case_no,
        case_year=case_year,
        court=court[:200] or None,
        bench=bench,
        stage=raw["stage"][:120] or None,
        next_date=next_date,
        petitioners=_parties(lines, "petitioner"),
        respondents=_parties(lines, "respondent"),
        disposed=bool(raw["decision_date"]),
    )
    out.found = [
        k
        for k in (
            "cnr", "case_type", "case_no", "case_year", "court", "bench", "stage", "next_date",
            "petitioners", "respondents",
        )
        if getattr(out, k)
    ]  # fmt: skip
    out.ok = bool(out.cnr or out.case_no) and bool(
        out.petitioners or out.respondents or out.next_date
    )
    return out
