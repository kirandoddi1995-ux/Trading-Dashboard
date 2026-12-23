"""ex_date_adjuster: purpose text, point-in-time selection, the 2% dividend rule (invented numbers)."""
import pandas as pd
import pytest

import ex_date_adjuster as ex


@pytest.mark.parametrize("text, expected", [
    ("Bonus 1:1", {"kind": "BONUS", "a": 1, "b": 1}),
    ("Bonus Issue 3:2", {"kind": "BONUS", "a": 3, "b": 2}),
    ("Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 2/- Per Share", {"kind": "SPLIT", "old_fv": 10.0, "new_fv": 2.0}),
    ("Face Value Consolidation - From Rs.2/- Per Share To Rs.10/- Per Share", {"kind": "CONSOLIDATION", "old_fv": 2.0, "new_fv": 10.0}),
    ("Dividend - Rs 5 Per Share", {"kind": "DIVIDEND", "amount": 5.0}),
    ("Special Dividend - Re 1 Per Share", {"kind": "DIVIDEND", "amount": 1.0}),
    ("Interim Dividend Declared - Rs. 5.50 Per Share", {"kind": "DIVIDEND", "amount": 5.5}),
    ("Dividend - Rs 1,250 Per Share", {"kind": "DIVIDEND", "amount": 1250.0}),
    ("Face Value Consolidation - From Rs 2 To Rs 1,000", {"kind": "CONSOLIDATION", "old_fv": 2.0, "new_fv": 1000.0}),
    ("Dividend - Rs 5 Per Share & Special Dividend Rs 2.50 Per Share", {"kind": "DIVIDEND", "amount": 7.5}),
    ("Annual General Meetingdividend - Rs 5 Per Share", {"kind": "DIVIDEND", "amount": 5.0}), ("Dividend - Rs5 Per Share", {"kind": "DIVIDEND", "amount": 5.0}),
    ("Face Value Split (Sub-Division) - From Rs10/- Per Share To Re1/- Per Share", {"kind": "SPLIT", "old_fv": 10.0, "new_fv": 1.0}), ("Annual General Meeting/Dividend - Rs Per Share", None),
    ("Dividend-Rs.8.50 Per Share (Including Special Dividend Of Rs.2/- Per Share)", {"kind": "DIVIDEND", "amount": 8.5}),
    ("Dividend - Rs 8 Per Share Including Special Dividend Of Rs 2 & Interim Dividend Rs 3", {"kind": "DIVIDEND", "amount": 11.0}), ("Dividend Including Special Dividend - Rs 8", None),
    ("Scheme Of Arrangement - Bonus Ncrps 46:1", None), ("Bonus Debentures 1:1", None), ("Rights - 7 Ccps And 7 Warrants:40", None), ("Demerger", None),
    ("Distribution - Rs 3 Per Unit Consist Of Re 1 Per Unit As Dividend/ Rs 2 Per Unit As Interest", None),
    ("Bonus 1:1.5", None), ("Bonus 1.5:1", None), ("Bonus 1:1 / Face Value Split - From Rs 10 To Rs 2", None),
    ("Bonus 1:1 / Dividend - Rs 5 Per Share", None),
    ("Annual General Meeting", None), ("Bonus 0:1", None), ("Face Value Split - From Rs 0 To Rs 2", None), ("Face Value Split - From Rs 1.2.3 To Rs 2", None), ("Face Value Split - From Rs 10 To Rs 2.5.1", None), ("Dividend - Rs 0 Per Share", None), ("Dividend - Rs 1.2.3 Per Share", None), ("Face Value Split - From Rs 10 To Rs 10", None), ("", None), (None, None),
])
def test_purpose_text_becomes_an_action_or_none(text, expected):
    """Known purposes parse; anything else is None (counted as unparsed by `plan`), never guessed."""
    assert ex.parse_purpose(text) == expected


def test_the_two_percent_dividend_rule():
    """2% or more of the previous close is extraordinary (F&O adjusted); less is not; bad numbers raise."""
    assert ex.extraordinary_dividend(2, 100) and not ex.extraordinary_dividend(1.99, 100)
    assert ex.extraordinary_dividend(0.58, 29) and not ex.extraordinary_dividend(0.57, 29)
    for bad in ((0, 100), (2, 0), (float("nan"), 100)):
        with pytest.raises(ValueError):
            ex.extraordinary_dividend(*bad)


ACTIONS = [{"ex_date": "2026-12-10", "purpose": "Bonus 1:1"}, {"ex_date": "2026-12-20", "purpose": "Face Value Split - From Rs 10 To Rs 2"},
           {"ex_date": "2026-12-05", "purpose": "Dividend - Rs 5 Per Share"}, {"ex_date": "2026-12-08", "purpose": "Rights Issue"}]


def test_plan_applies_only_what_is_known_by_the_as_of_day_and_counts_the_rest():
    """A later ex-date is `future` (not known to happen yet), dividends are listed not applied, unreadable purposes are counted."""
    p = ex.plan(ACTIONS, "2026-12-10")
    assert [a["kind"] for a in p["apply"]] == ["BONUS"] and [a["kind"] for a in p["future"]] == ["SPLIT"]
    assert p["dividends"] == [{"ex_date": "2026-12-05", "amount": 5.0}] and len(p["unparsed"]) == 1
    assert [a["kind"] for a in ex.plan(ACTIONS, "2026-12-09")["apply"]] == []
    with pytest.raises(ValueError):
        ex.plan([{"purpose": "Bonus 1:1"}], "2026-12-10")


def test_adjust_as_of_halves_earlier_prices_for_a_one_to_one_bonus_and_doubles_volume():
    """Bars before the ex-date are scaled by 0.5 (volume by 2); the ex-date bar and later ones are untouched; a future action changes nothing."""
    days = pd.date_range("2026-12-07", periods=5)
    bars = pd.DataFrame({"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0, "Volume": 10.0}, index=days)
    out, counts = ex.adjust_as_of(bars, ACTIONS, "2026-12-10")
    assert out["Close"].tolist() == [50.0, 50.0, 50.0, 100.0, 100.0] and out["Volume"].tolist() == [20.0, 20.0, 20.0, 10.0, 10.0]
    assert counts == {"apply": 1, "future": 1, "dividends": 1, "unparsed": 1} and bars["Close"].eq(100.0).all()
    assert ex.adjust_as_of(bars, ACTIONS, "2026-12-09")[0]["Close"].eq(100.0).all()


def test_time_zone_aware_ex_dates_are_compared_by_their_own_calendar_day():
    """An ex-date stamped +05:30 compares with a plain as-of day without an error, and keeps its local day."""
    actions = [{"ex_date": "2026-12-10T00:00:00+05:30", "purpose": "Bonus 1:1"}]
    assert len(ex.plan(actions, "2026-12-10")["apply"]) == 1 and len(ex.plan(actions, "2026-12-09")["future"]) == 1
    assert len(ex.plan([{"ex_date": "2026-12-10", "purpose": "Bonus 1:1"}], pd.Timestamp("2026-12-10T09:00:00+05:30"))["apply"]) == 1
