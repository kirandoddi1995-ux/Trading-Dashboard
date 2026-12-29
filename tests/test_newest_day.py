"""The day the provider's daily history does not have yet, on invented prices."""
import datetime as dt

import pandas as pd
import pytest

import page_stocks as ps

REAL_QUOTES = ps._quotes          # before conftest puts one that never answers in its place
HISTORY = pd.DataFrame({"Open": [1.0, 2.0], "High": [3.0, 3.0], "Low": [1.0, 1.0], "Close": [2.0, 2.5], "Volume": [10.0, 20.0]}, index=pd.DatetimeIndex(["2026-12-23", "2026-12-24"]))


def at(text: str) -> dt.datetime:
    """A moment in India."""
    return dt.datetime.fromisoformat(text).replace(tzinfo=ps.IST)


def session(day: dt.date, last: str = "15:29") -> pd.DataFrame:
    """The minutes of one day until `last`."""
    index = pd.date_range(f"{day} 09:15", f"{day} {last}", freq="min")
    return pd.DataFrame({"Open": 2.6, "High": 2.9, "Low": 2.4, "Close": 2.7, "Volume": 2.0}, index=index)


@pytest.mark.parametrize(("moment", "day"), [("2026-12-28 23:52", "2026-12-28"), ("2026-12-28 15:31", "2026-12-28"), ("2026-12-28 15:30", "2026-12-25"), ("2026-12-29 02:00", "2026-12-28"), ("2026-12-27 12:00", "2026-12-25")])
def test_the_last_session_that_is_over(moment, day):
    assert str(ps.last_session(at(moment))) == day


def test_the_missing_day_is_made_from_its_minutes():
    found = ps.newest(HISTORY, session, at("2026-12-28 23:52"))
    assert len(found) == 3 and found.index[-1] == pd.Timestamp("2026-12-28") and found.iloc[-1].tolist() == [2.6, 2.9, 2.4, 2.7, 750.0]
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


def quoted(last: float = 2.6, before: float = 2.5, day: str = "2026-12-28") -> dict:
    """A quote after the close, as Upstox sends it."""
    when = dt.datetime.fromisoformat(f"{day} 15:29").replace(tzinfo=ps.IST)
    return {"last_price": last, "net_change": last - before, "average_price": last, "volume": 70, "last_trade_time": str(int(when.timestamp() * 1000)), "ohlc": {"open": last * 0.99, "high": last * 1.02, "low": last * 0.98, "close": last}}


def test_hundreds_of_stocks_get_the_newest_day_from_one_reading(monkeypatch):
    """Each gets its bar; a split, a stock that did not trade and one without a quote keep their history, and none costs a request of its own."""
    asked = []
    answers = {"NSE_EQ|A": quoted(), "NSE_EQ|SPLIT": quoted(0.52, 0.5), "NSE_EQ|OLD": quoted(day="2026-12-24")}
    monkeypatch.setattr(ps, "_quotes", lambda keys, token: asked.append(list(keys)) or answers)
    monkeypatch.setattr(ps, "minutes", lambda *a: pytest.fail("no request for each stock"))
    read = ps.with_newest(lambda key: HISTORY, ["NSE_EQ|A", "NSE_EQ|SPLIT", "NSE_EQ|OLD", "NSE_EQ|NONE"], "T", "", at("2026-12-28 20:00"))
    found = read("NSE_EQ|A")
    assert found.index[-1] == pd.Timestamp("2026-12-28") and found["Close"].iloc[-1] == 2.6 and found["Volume"].iloc[-1] == 70 and list(found.columns) == list(HISTORY.columns)
    assert all(read(f"NSE_EQ|{s}") is HISTORY for s in ("SPLIT", "OLD", "NONE")) and len(asked) == 1


def test_an_index_and_a_lone_stock_without_a_quote_are_made_from_minutes(monkeypatch):
    """The index has no quote with a volume; a lone stock may cost one request more; a split seen in the minutes is left out."""
    monkeypatch.setattr(ps, "minutes", lambda key, day, token, url: session(day))
    late = at("2026-12-28 20:00")
    assert ps.with_newest(lambda key: HISTORY, ["NSE_INDEX|Nifty 50", "NSE_EQ|A", "NSE_EQ|B"], "T", "", late)("NSE_INDEX|Nifty 50").index[-1] == pd.Timestamp("2026-12-28")
    assert len(ps.with_newest(lambda key: HISTORY, ["NSE_EQ|A"], "T", "", late)("NSE_EQ|A")) == 3
    assert ps.with_newest(lambda key: HISTORY * 10, ["NSE_EQ|A"], "T", "", late)("NSE_EQ|A").shape == HISTORY.shape


def test_nothing_is_asked_when_the_history_has_the_day(monkeypatch):
    """In the morning and during a session the history is whole."""
    monkeypatch.setattr(ps, "_quotes", lambda *a: pytest.fail("not needed"))
    assert ps.with_newest(lambda key: HISTORY, ["NSE_EQ|A", "NSE_EQ|B"], "T", "", at("2026-12-25 11:00"))("NSE_EQ|A") is HISTORY


def test_every_page_reads_daily_prices_the_shared_way():
    """No page may build a reader of its own: four of them lacked the newest day in the evening, the last one written after the first was mended."""
    from pathlib import Path
    pages = sorted((Path(__file__).resolve().parents[1] / "pages").glob("*.py"))
    wrong = [(p.name, word) for p in pages for word in ("upstox_loader", "fetch_daily_candles", "historical-candle", "with_newest", "candle_relay.client(_url)") if word in p.read_text(encoding="utf-8")]
    assert len(pages) > 15 and not wrong


def test_the_quotes_are_counted_and_a_failure_is_not_kept(monkeypatch):
    """1,100 stocks are three reads of the pages' share; during a scan none is made; after a failure it is asked again."""
    import intraday_view as iv
    import scan_guard as guard
    ps._quote_part.clear()
    counted, answers = [], [{"error": "RATE_LIMITED"}, *[{"quotes": {"K": {}}}] * 9]
    monkeypatch.setattr(guard, "_reads", counted)
    monkeypatch.setattr(guard, "blocked", lambda now: False)
    monkeypatch.setattr(iv, "fetch", lambda token, keys: answers.pop(0))
    keys = [f"NSE_EQ|{n}" for n in range(1100)]
    assert REAL_QUOTES(keys[:3], "T") == {} and REAL_QUOTES(keys[:3], "T") == {"K": {}} and len(counted) == 2
    assert REAL_QUOTES(keys[:3], "T") == {"K": {}} and len(counted) == 2          # kept
    assert REAL_QUOTES(keys, "T") and len(counted) == 5
    monkeypatch.setattr(guard, "blocked", lambda now: True)
    assert REAL_QUOTES(["NSE_EQ|new"], "T") == {} and len(counted) == 5


def test_the_swing_scan_stands_at_one_close(monkeypatch):
    """The stocks have the new session, NIFTY not: all are taken at NIFTY's close, it is said, and the next press reads again."""
    import swing_setups
    from test_swing_setups import MEMBERS, _loader, _radar_page
    scans = []

    def daily(keys, token, url, days, today, **how):
        """The bars, with one day more for the stocks."""
        def read(key):
            """One key."""
            bars = _loader(key)
            return bars if key.startswith("NSE_INDEX") else pd.concat([bars, bars.iloc[-1:].set_axis([bars.index[-1] + pd.Timedelta(days=1)])])
        scans.append(1)
        return read
    monkeypatch.setattr(ps, "daily", daily)
    monkeypatch.setattr(swing_setups, "closed_day", lambda day: False)
    out = _radar_page(monkeypatch, members=MEMBERS, token="test-only", click=True)
    assert not out.exception and any("could not be read yet" in w.value for w in out.warning) and "FIRE" in out.dataframe[0].value["symbol"].tolist()
    out.button[0].click().run()
    assert len(scans) == 2
