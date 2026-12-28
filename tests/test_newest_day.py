"""The day the provider's daily history does not have yet, on invented prices."""
import datetime as dt

import pandas as pd
import pytest

import page_stocks as ps

HISTORY = pd.DataFrame({"Open": [1.0, 2.0], "High": [3.0, 3.0], "Low": [1.0, 1.0], "Close": [2.0, 2.5], "Volume": [10.0, 20.0]}, index=pd.DatetimeIndex(["2026-12-23", "2026-12-24"]))


def at(text: str) -> dt.datetime:
    """A moment in India."""
    return dt.datetime.fromisoformat(text).replace(tzinfo=ps.IST)


def session(day: dt.date, last: str = "15:29") -> pd.DataFrame:
    """The minutes of one day until `last`."""
    index = pd.date_range(f"{day} 09:15", f"{day} {last}", freq="min")
    return pd.DataFrame({"Open": 5.0, "High": 6.0, "Low": 4.0, "Close": 5.5, "Volume": 2.0}, index=index)


@pytest.mark.parametrize(("moment", "day"), [("2026-12-28 23:52", "2026-12-28"), ("2026-12-28 15:31", "2026-12-28"), ("2026-12-28 15:30", "2026-12-25"), ("2026-12-29 02:00", "2026-12-28"), ("2026-12-27 12:00", "2026-12-25")])
def test_the_last_session_that_is_over(moment, day):
    assert str(ps.last_session(at(moment))) == day


def test_the_missing_day_is_made_from_its_minutes():
    found = ps.newest(HISTORY, session, at("2026-12-28 23:52"))
    assert len(found) == 3 and found.index[-1] == pd.Timestamp("2026-12-28") and found.iloc[-1].tolist() == [5.0, 6.0, 4.0, 5.5, 750.0]
    assert found.iloc[:2].equals(HISTORY)
    abroad = HISTORY.tz_localize("Asia/Kolkata")
    assert ps.newest(abroad, session, at("2026-12-28 23:52")).index.tz == abroad.index.tz


def test_a_holiday_a_broken_session_and_a_failed_read_leave_the_history_alone():
    def fails(day):
        """The provider does not answer."""
        raise RuntimeError("no")
    for read in (lambda day: pd.DataFrame(), lambda day: session(day, "13:00"), fails):
        assert ps.newest(HISTORY, read, at("2026-12-28 23:52")) is HISTORY


def test_nothing_is_read_when_the_day_is_there():
    def never(day):
        """Must not be asked."""
        raise AssertionError
    assert ps.newest(HISTORY, never, at("2026-12-24 20:00")) is HISTORY and ps.newest(HISTORY.iloc[:0], never, at("2026-12-28 20:00")).empty


def test_today_is_drawn_only_while_it_runs():
    day = dt.date(2026, 12, 28)
    found, until = ps.with_today(HISTORY, lambda: session(day, "11:00"), at("2026-12-28 11:01"))
    assert found.index[-1] == pd.Timestamp(day) and f"{until:%H:%M}" == "11:00" and found["Volume"].iloc[-1] == 212.0
    for moment in ("2026-12-28 09:10", "2026-12-28 15:31", "2026-12-27 11:00"):
        assert ps.with_today(HISTORY, lambda: session(day), at(moment))[1] is None
    assert ps.with_today(HISTORY, pd.DataFrame, at("2026-12-28 11:01"))[0] is HISTORY


def test_the_chart_says_that_today_is_not_finished(monkeypatch):
    """The page with a session that runs."""
    from test_technical_view import fresh_bars, run_page
    monkeypatch.setattr(ps, "with_today", lambda history, read, now: (history, pd.Timestamp("2026-12-28 11:00")))
    out = run_page(monkeypatch, loader=lambda k: fresh_bars())
    assert not out.exception and any("today's until 11:00: it is not finished" in c.value for c in out.caption)

    def fails(*_):
        """The provider does not answer."""
        raise RuntimeError("no")
    monkeypatch.setattr(ps, "with_today", fails)
    out = run_page(monkeypatch, loader=lambda k: fresh_bars())
    assert not out.exception and any("Today's candle could not be read" in c.value for c in out.caption)
