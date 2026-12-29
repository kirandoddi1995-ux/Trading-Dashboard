"""The case against a stock, on invented figures."""
import datetime as dt

import pandas as pd
import pytest

import case_against as ca
import holding_notes as hn


def table(**lines) -> pd.DataFrame:
    """Checklist rows: name=(reading, what the filings say)."""
    return pd.DataFrame([{"check": k.replace("_", " "), "the filings say": says, "rule of thumb": "at most 1x", "reading": reading} for k, (reading, says) in lines.items()])


def test_only_what_is_against_it_is_shown_and_sorted_by_the_day_of_the_note():
    now = ca.readings([table(Debt=(hn.LOOK, "2.0x"), Cash=(hn.LOOK, "0.2x"), Sales=(hn.LOOK, "-3%"), Return=(hn.GOOD, "20%"), Pledge=(hn.UNKNOWN, ""))], ["debt above 2x equity"])
    then = ca.readings([table(Debt=(hn.GOOD, "0.5x"), Cash=(hn.LOOK, "0.3x"), Sales=(hn.UNKNOWN, ""), Return=(hn.LOOK, "9%"), Pledge=(hn.LOOK, "4%"))], [])
    found = ca.compare(now, then)
    assert found[ca.NEW] == ["Debt: 2.0x (rule of thumb: at most 1x)", "Debt above 2x equity"]
    assert found[ca.OLD] == ["Cash: 0.2x (rule of thumb: at most 1x)"] and found[ca.ON_FILE] == ["Sales: -3% (rule of thumb: at most 1x)"]
    assert found["better"] == ["Return"] and ca.answered(now) == (5, 6)


def test_without_a_note_nothing_is_called_new_and_without_old_filings_neither():
    now = ca.readings([table(Debt=(hn.LOOK, "2.0x"))], ["debt above 2x equity"])
    assert len(ca.compare(now, None)[ca.OLD]) == 2 and not ca.compare(now, None)[ca.NEW]
    nothing = ca.readings([table(Debt=(hn.UNKNOWN, ""))], [])
    assert len(ca.compare(now, nothing)[ca.ON_FILE]) == 2 and not ca.compare(now, nothing)[ca.NEW]
    assert ca.compare({}, {})["better"] == []


def test_a_new_quarter_that_is_bad_again_is_not_new():
    a, b = ({"check": f"Profit of the {q}", "the filings say": "-5%", "rule of thumb": "above a year ago", "reading": hn.LOOK} for q in ("quarter to Sep 2026", "quarter to Jun 2026"))
    found = ca.compare(ca.readings([pd.DataFrame([a])], []), ca.readings([pd.DataFrame([b])], []))
    assert found[ca.OLD] == ["Profit of the quarter to Sep 2026: -5%"] and not found[ca.NEW]
    assert ca._question("Profit of the last quarter") == ca._question("Profit of the quarter to Sep 2026")


def test_the_price_since_the_note():
    days = pd.to_datetime(["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"])
    close, bench = pd.Series([100.0, 120.0, 90.0, 95.0], days), pd.Series([10.0, 10.0, 10.0, 11.0], days)
    found = ca.since(close, bench, dt.date(2026, 12, 1))
    assert found["stock"] == pytest.approx(-5) and found["nifty"] == pytest.approx(10) and found["deepest"] == pytest.approx(-25)
    assert "-5.0%" in ca.since_words(found) and "15.0 points worse" in ca.since_words(found) and "25.0%" in ca.since_words(found)
    assert ca.since(close, None, dt.date(2026, 12, 2))["nifty"] is None and "NIFTY" not in ca.since_words(ca.since(close, None, dt.date(2026, 12, 2)))
    assert ca.since(close, bench, dt.date(2026, 12, 4)) is None and ca.since(close, bench, dt.date(2026, 11, 1)) is None and ca.since(close[:1], bench, dt.date(2026, 12, 20)) is None


def test_the_page_holds_the_filings_of_today_against_those_of_the_day_of_the_note(monkeypatch):
    """Owned with a note from before the pledge was filed: the pledge is new, the table of all own stocks counts it, the owner's own words stand beside it."""
    from test_fundamentals_view import UTC, notes_page, one_industry, pledge_row
    _, names = one_industry(5)
    note = {"saved_at": dt.datetime(2026, 8, 20, tzinfo=UTC), "reason": "r", "must_hold": "no pledge", "look_again": dt.date(2027, 2, 1), "answers": {"wrong": "a pledge"}}
    early, late = pledge_row(names[3], "2026-06-30", 0.0), pledge_row(names[3], "2026-09-30", 40.0)
    early |= {"available_at": dt.datetime(2026, 7, 20, tzinfo=UTC), "observed_at": dt.datetime(2026, 7, 20, tzinfo=UTC)}
    late |= {"available_at": dt.datetime(2026, 10, 20, tzinfo=UTC), "observed_at": dt.datetime(2026, 10, 20, tzinfo=UTC)}
    out, _ = notes_page(monkeypatch, stored={names[3]: [note]}, pledges=[early, late])
    assert not out.exception and any("Promoter shares pledged: 40.0%" in t.value for t in out.text) and any("New since your note" in m.value for m in out.markdown)
    mine = next(d.value for d in out.dataframe if "speaks against it" in d.value.columns)
    assert mine.iloc[0]["stock"] == names[3] and int(mine.iloc[0]["new since my first note"]) >= 1
    assert any("must stay true: no pledge" in t.value for t in out.text) and any("prove you wrong: a pledge" in t.value for t in out.text)


def test_a_fault_leaves_the_notes_reachable(monkeypatch):
    """The comparison breaks: it is said, and the form is still there."""
    from test_fundamentals_view import notes_page, one_industry
    _, names = one_industry(5)
    monkeypatch.setattr(ca, "compare", lambda now, then: 1 / 0)
    out, _ = notes_page(monkeypatch, held=[{"ticker": names[3], "entry_price": 200.0}])
    assert not out.exception and sum("could not be worked out (ZeroDivisionError)" in w.value for w in out.warning) == 2 and any(b.label == "Save my note" for b in out.button)
