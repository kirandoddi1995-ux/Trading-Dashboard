"""Company news that matters: which announcements are kept, how loud each is, and what is refused."""
from __future__ import annotations

import datetime as dt
import json

import pytest

import company_notices as cn
import exchange_daily as ed

NOW = dt.datetime(2026, 12, 22, 14, 0, tzinfo=dt.timezone.utc)
FIRST, LAST = dt.date(2026, 12, 16), dt.date(2026, 12, 22)
URL = "https://nsearchives.nseindia.com/corporate/x.pdf"


def filing(kind, text="", number="1", **over):
    """One announcement as the exchange lists it."""
    return {"symbol": "AAA", "desc": kind, "an_dt": "21-Dec-2026 18:59:35", "seq_id": number, "attchmntText": text, "attchmntFile": URL, **over}


def parse(*filings, dull=400):
    """The kept rows of an answer that also holds `dull` announcements nobody needs."""
    raw = json.dumps([*(filing("Trading Window", number=f"d{i}") for i in range(dull)), *filings]).encode()
    return cn.parse(raw, FIRST, LAST, observed_at=NOW)


def test_an_auditor_who_leaves_is_loud_and_the_filing_can_be_opened():
    """Weight 2, the day of the filing, its number as key, its address; no text."""
    row, = parse(filing("Resignation of  Statutory Auditor", "A Limited has informed the Exchange about Resignation of Statutory Auditor"))
    assert (row["kind"], row["symbol"], row["key"], row["value"], row["trade_date"]) == ("notice", "AAA", "1", 2, dt.date(2026, 12, 21))
    assert json.loads(row["detail"]) == {"what": "the auditor resigned", "kind": "Resignation of Statutory Auditor", "at": "18:59", "file": URL}


@pytest.mark.parametrize(("kind", "text", "kept"), [
    ("Resignation", "A Limited has informed the Exchange regarding Resignation of Mr X as Chief Executive Officer of the company", True),
    ("Cessation", "Cessation of Ms X as Managing Director", True),
    ("Resignation", "Resignation of Mr X as Chief Growth Officer", False),
    ("Suspension of Trading", "trading in equity shares of A Limited shall be suspended", True),
    ("Suspension of Trading", "trading in Non-Convertible Debentures of A Limited shall be suspended on account of Maturity", False),
    ("A kind nobody has seen", "fraud", False)])
def test_only_what_the_text_supports_is_kept(kind, text, kept):
    """People who do not run the company, matured bonds and unknown kinds are left out; a person's name is never stored."""
    rows = parse(filing("Fraud/Default/Arrest", "Mr Y was arrested", number="9"), filing(kind, text))
    assert ("1" in {r["key"] for r in rows}) is kept and not any("Mr" in r["detail"] or "Ms" in r["detail"] for r in rows)


@pytest.mark.parametrize(("text", "said"), [
    ("KEC International wins New Orders of Rs. 1,407 crores", "KEC International wins New Orders of Rs. 1,407 crores"),
    ("A Limited has informed the Exchange about Bagging/Receiving of orders/contracts", None),
    ("A Limited has informed the Exchange about Disclosure under Regulation 30 of SEBI (LODR)", None),
    ("A Limited has informed the Exchange about  an award of Rs 5 crore", "an award of Rs 5 crore"), ("w" * 900, "w" * cn.TEXT), ("", None)])
def test_the_companys_words_are_kept_only_when_they_add_something(text, said):
    """An order is shown, not judged: weight 0."""
    row, = parse(filing("Bagging/Receiving of orders/contracts", text))
    assert row["value"] == cn.SHOWN and json.loads(row["detail"]).get("said") == said


def test_a_repeated_filing_is_one_row_and_a_strange_one_is_left_out():
    """The same number twice; no time, no number, a bad symbol, an address elsewhere."""
    good = filing("Credit Rating- Revision")
    rows = parse(good, good, filing("Credit Rating", number="2", an_dt="yesterday"), filing("Credit Rating", number=""), filing("Credit Rating", number="3", symbol="a b"),
                 filing("Credit Rating", number="4", attchmntFile="https://example.com/x.pdf"))
    assert [r["key"] for r in rows] == ["1", "4"] and "file" not in json.loads(rows[1]["detail"])


def test_a_short_answer_or_one_without_a_known_kind_is_refused():
    """The exchange renamed its kinds, or sent only a part: never stored as a quiet week."""
    for filings, dull in (([filing("Credit Rating")], 10), ([], 400)):
        with pytest.raises(ed.FactError, match="announcements answer"):
            parse(*filings, dull=dull)
    with pytest.raises(ed.FactError):
        cn.parse(b'{"error": "x"}', FIRST, LAST, observed_at=NOW)


def test_the_days_are_read_in_whole_weeks_without_a_hole():
    """7 days are one address, 30 days five."""
    assert len(cn.plan(LAST, 7, observed_at=NOW)) == 1
    pages = [url for _, url, _ in cn.plan(LAST, 30, observed_at=NOW)]
    assert len(pages) == 5 and pages[0].endswith("from_date=16-12-2026&to_date=22-12-2026") and pages[1].endswith("from_date=09-12-2026&to_date=15-12-2026")
