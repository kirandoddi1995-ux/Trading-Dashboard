"""The 2027 holiday list of NSE circular FAOP78112 (22 Dec 2026), day by day."""
import datetime as dt

import pytest

import nifty_session_calendar as cal

HOLIDAYS_2027 = {dt.date(2027, m, d): name for m, d, name in (
    (1, 26, "Tuesday"), (3, 10, "Wednesday"), (3, 22, "Monday"), (3, 26, "Friday"), (4, 14, "Wednesday"), (4, 15, "Thursday"), (4, 19, "Monday"), (5, 17, "Monday"), (6, 16, "Wednesday"))}


def test_2027_has_the_circulars_ten_weekday_holidays_and_no_other():
    """Each listed date falls on the weekday the circular prints. Every other weekday is a regular 9:15 to 15:30 session, and every weekend day is closed."""
    assert all(day.strftime("%A") == name for day, name in HOLIDAYS_2027.items())
    day, regular = dt.date(2027, 1, 1), 0
    while day.year == 2027:
        got = cal.cash_session(day)
        if day == dt.date(2027, 10, 29):          # Friday, Diwali: a holiday with an evening session whose hours are not announced
            assert got["kind"] == "SPECIAL" and got["windows"] is None and got["source"].endswith("FAOP78112.pdf")
        elif day.weekday() >= 5 or day in HOLIDAYS_2027:
            assert got["kind"] == "CLOSED" and got["windows"] == []
        else:
            assert got == {"kind": "REGULAR", "windows": [("09:15", "15:30")], "source": "https://nsearchives.nseindia.com/content/circulars/FAOP78112.pdf"}
            regular += 1
        day += dt.timedelta(days=1)
    assert regular == 261 - 10


def test_the_first_year_without_a_list_is_still_refused():
    """2028 is not guessed."""
    with pytest.raises(ValueError, match="YEAR_UNREVIEWED"):
        cal.cash_session(dt.date(2028, 1, 3))
