"""Opening range: invented minutes, every fill worked out by hand (no network)."""
import datetime as dt

import pandas as pd
import pytest

import nse_industry
import opening_range as orb
from daily_candles import HistoryUnavailable

DAY = dt.date(2026, 12, 21)
NOW = dt.datetime(2026, 12, 22, 12, 0, tzinfo=dt.timezone(dt.timedelta(hours=5, minutes=30)))


def day(changes=None, drop=(), last="15:29"):
    """A quiet day: every minute 100 to 101, closing 100.5. `changes` {"HH:MM": (open, high, low, close)}."""
    index = pd.date_range(f"{DAY} 09:15", f"{DAY} {last}", freq="min")
    bars = pd.DataFrame({"Open": 100.5, "High": 101.0, "Low": 100.0, "Close": 100.5}, index=index)
    for at, row in (changes or {}).items():
        bars.loc[pd.Timestamp(f"{DAY} {at}")] = row
    return bars.drop([pd.Timestamp(f"{DAY} {d}") for d in drop])


def at(out, name):
    """HH:MM of a time in the result."""
    return out[name].strftime("%H:%M")


UP = {"10:00": (100.5, 102, 100.5, 101.5), "10:01": (101.6, 102, 101.2, 101.8)}
DOWN = {"10:00": (100.5, 100.5, 99, 99.5), "10:01": (99.4, 99.8, 99, 99.2)}


def above(start, end, price=102.0):
    """Minutes that trade around `price`."""
    return {f"{t:%H:%M}": (price, price + 0.2, price - 0.2, price) for t in pd.date_range(f"2026-01-01 {start}", f"2026-01-01 {end}", freq="min")}


def test_a_breakout_is_entered_next_minute_and_closed_at_ten_past_three():
    """Range 100 to 101, close 101.5 at 10:00, in at 101.6, stop 100 (risk 1.6), out at the 15:10 open of 104: +2.4 = 1.5R."""
    out = orb.replay(day({**above("10:02", "15:29"), **UP, "15:10": (104, 104.2, 103, 103)}))
    assert (out["status"], out["side"], out["high"], out["low"], out["stop"], out["entry"], out["exit"], out["reason"]) == ("TRADE", "long", 101, 100, 100, 101.6, 104, "15:10 exit")
    assert (at(out, "trigger_at"), at(out, "entry_at"), at(out, "exit_at")) == ("10:00", "10:01", "15:10") and out["result_R"] == pytest.approx(1.5) and out["result_pct"] == pytest.approx(2.4 / 101.6 * 100) and out["missing"] == 0


def test_a_short_breakout_is_the_mirror_image():
    """Close 99.5, short at 99.4, stop 101 (risk 1.6), covered at 97.8: +1R. A high of exactly 101 stops it instead."""
    low = above("10:02", "15:29", 98.0)
    out = orb.replay(day({**low, **DOWN, "15:10": (97.8, 98, 97, 97)}))
    assert out["side"] == "short" and out["stop"] == 101 and out["result_R"] == pytest.approx(1.0)
    out = orb.replay(day({**low, **DOWN, "11:00": (99, 101, 98, 99)}))
    assert out["reason"] == "stop" and out["exit"] == 101 and out["result_R"] == pytest.approx(-1.0)


def test_the_stop_fills_at_the_stop_or_at_a_worse_open():
    """A low of 100 fills at 100; a minute opening at 98 fills at 98. The entry minute itself can stop the trade."""
    good = above("10:02", "15:29")
    assert orb.replay(day({**good, **UP, "11:00": (101, 101, 100, 101)}))["exit"] == 100
    out = orb.replay(day({**good, **UP, "11:00": (98, 101, 97, 101)}))
    assert out["exit"] == 98 and out["reason"] == "opened past the stop" and out["result_R"] < -1
    assert at(orb.replay(day({**good, **UP, "10:01": (101.6, 102, 99, 101)})), "exit_at") == "10:01"


def test_days_without_a_trade_say_why():
    """No close outside; a high outside with a close inside is no breakout; 14:31 is too late, 14:30 is not; an entry that opens beyond the stop is not taken."""
    late = lambda t: day({t: (100.5, 102, 100.5, 101.5)})
    assert orb.replay(day())["status"] == orb.replay(day({"10:00": (100.5, 103, 100, 100.8)}))["status"] == orb.replay(late("14:31"))["status"] == "NO_BREAKOUT"
    assert orb.replay(late("14:30"))["status"] == "TRADE"
    assert orb.replay(day({**UP, "10:01": (99, 99, 98, 99)}))["status"] == "NO_ENTRY"


def test_the_range_length_moves_the_breakout():
    """A 09:20 close of 105 breaks the 5-minute range and is part of the 15-minute one."""
    bars = day({"09:20": (100.5, 105, 100, 105)})
    assert at(orb.replay(bars, 5), "trigger_at") == "09:20" and orb.replay(bars, 15)["high"] == 105
    with pytest.raises(ValueError, match="one of"):
        orb.replay(bars, 7)


def test_missing_minutes_are_refused_in_the_range_and_counted_after_it():
    """12 of the first 15 minutes are enough, 11 are not, and 09:15 must be there. Two minutes missing while the trade is on are counted, ones before it are not."""
    assert orb.replay(day(drop=("09:20", "09:21", "09:22")))["status"] == "NO_BREAKOUT"
    for drop in (("09:20", "09:21", "09:22", "09:23"), ("09:15",)):
        with pytest.raises(ValueError, match="first 15 minutes"):
            orb.replay(day(drop=drop))
    assert orb.replay(day({**above("10:02", "15:29"), **UP}, drop=("09:40", "11:00", "11:01")))["missing"] == 2
    with pytest.raises(ValueError, match="holiday"):
        orb.replay(day().iloc[:0])


def test_a_day_still_running_leaves_the_trade_open():
    """At 10:30 the trade is marked at the last close; when the breakout minute is the last one there is no entry yet."""
    out = orb.replay(day({**above("10:02", "10:30"), **UP}, last="10:30"))
    assert out["status"] == "OPEN" and out["exit"] == 102 and out["reason"] == "still open"
    out = orb.replay(day({"10:00": UP["10:00"]}, last="10:00"))
    assert out["status"] == "OPEN" and "entry" not in out
    assert orb.replay(day(last="14:29"))["status"] == "WAITING" and orb.replay(day(last="14:30"))["status"] == "NO_BREAKOUT"          # there is still time until 14:30


def test_a_day_that_is_over_is_never_shown_as_running():
    """Prices that stop at 11:00 on a finished day: refused, with or without a breakout. A trade stopped out before the gap stays, and so does a day without a breakout by 14:30."""
    for bars in (day({**above("10:02", "11:00"), **UP}, last="11:00"), day(last="11:00")):
        with pytest.raises(ValueError, match="stop at 11:00"):
            orb.replay(bars, over=True)
    assert orb.replay(day({**UP, "10:30": (100, 100, 90, 95)}, last="11:00"), over=True)["status"] == "TRADE" and orb.replay(day(last="14:30"), over=True)["status"] == "NO_BREAKOUT"


def test_no_trade_is_made_up_after_the_closing_time():
    """Broken out at 14:30, next price at 15:10: there was nothing to enter. At 15:09 there was."""
    gap = [f"{h}:{m:02d}" for h, m in ((t // 60, t % 60) for t in range(14 * 60 + 31, 15 * 60 + 10))]
    late = {"14:30": UP["10:00"], **above("15:09", "15:29")}
    with pytest.raises(ValueError, match="between the breakout at 14:30 and 15:10"):
        orb.replay(day(late, drop=gap))
    assert at(orb.replay(day(late, drop=gap[:-1])), "entry_at") == "15:09"


def test_a_late_entry_or_exit_is_counted_and_named():
    """The 10:01 entry minute is missing: in at 10:02, one minute counted. The 15:10 minute is missing: out at 15:11 under its own name."""
    good = {**above("10:02", "15:29"), **UP}
    out = orb.replay(day(good, drop=("10:01",)))
    assert at(out, "entry_at") == "10:02" and out["missing"] == 1 and out["reason"] == "15:10 exit"
    out = orb.replay(day(good, drop=("15:10",)))
    assert at(out, "exit_at") == "15:11" and out["reason"] == "first price after 15:10" and out["missing"] == 1


class Client:
    """Answers one request."""

    def __init__(self, status=200, body=None):
        """What to answer."""
        self.status_code, self.body, self.url = status, body, None

    def get(self, url, headers, timeout):
        """Keep the address."""
        self.url = url
        return self

    def json(self):
        """The body, or not JSON."""
        if self.body is None:
            raise ValueError("x")
        return self.body


def candle(stamp):
    """One of Upstox's rows."""
    return [stamp, 100, 101, 99, 100, 5, 0]


def test_only_finished_minutes_of_the_session_are_kept():
    """A past day by its date; today from the intraday address, without the minute still running, pre-open bars or another day."""
    body = {"data": {"candles": [candle(f"2026-12-22T{t}:00+05:30") for t in ("12:00", "11:59", "09:15", "09:14", "15:30")] + [candle("2026-12-21T10:00:00+05:30")]}}
    client = Client(body=body)
    bars = orb.fetch_minutes(client, "T", "NSE_EQ|A", NOW.date(), now=NOW)
    assert [f"{t:%H:%M}" for t in bars.index] == ["09:15", "11:59"] and client.url.endswith("/intraday/NSE_EQ%7CA/minutes/1")
    assert len(orb.fetch_minutes(client, "T", "NSE_EQ|A", DAY, now=NOW)) == 1 and client.url.endswith("/NSE_EQ%7CA/minutes/1/2026-12-21/2026-12-21")
    past = Client(body={"data": {"candles": [candle(f"2026-12-21T{t}:00+05:30") for t in ("15:29", "15:30")]}})
    assert [f"{t:%H:%M}" for t in orb.fetch_minutes(past, "T", "K", DAY, now=NOW).index] == ["15:29"]
    assert orb.fetch_minutes(Client(body={"data": {"candles": []}}), "T", "K", DAY, now=NOW).empty


@pytest.mark.parametrize("ago, asked", [(1, 2), (5, 2), (6, 1)])
def test_a_session_not_yet_in_the_history_is_read_from_the_last_session(ago, asked):
    """The night after: history is empty, the intraday address still has the day. It is asked for a recent day only, and another day's bars are dropped."""
    when = NOW.date() - dt.timedelta(days=ago)
    urls = []

    class Night(Client):
        """History has nothing; the last session's address has the day and a bar of another one."""

        def get(self, url, headers, timeout):
            """Answer by address."""
            urls.append(url)
            candles = [candle(f"{when}T10:00:00+05:30"), candle(f"{when - dt.timedelta(days=1)}T10:01:00+05:30")] if "/intraday/" in url else []
            return Client(body={"data": {"candles": candles}})
    bars = orb.fetch_minutes(Night(), "T", "K", when, now=NOW)
    assert len(urls) == asked and [str(t) for t in bars.index] == ([f"{when} 10:00:00"] if asked == 2 else [])


@pytest.mark.parametrize("client, error", [(Client(401), PermissionError), (Client(500, {"data": {"candles": []}}), HistoryUnavailable), (Client(), HistoryUnavailable), (Client(body={"data": None}), HistoryUnavailable), (Client(body=[]), HistoryUnavailable)])
def test_a_bad_answer_is_an_error_never_an_empty_day(client, error):
    """Rejected token, server error, no JSON, no list."""
    with pytest.raises(error):
        orb.fetch_minutes(client, "T", "K", DAY, now=NOW)


def page(monkeypatch, minutes, pick=1):
    """The technical page on a stock (or NIFTY, the page's default, for pick 0) with invented minutes, after one press of the button."""
    from test_technical_view import fresh_bars, run_page
    monkeypatch.setattr(orb, "fetch_minutes", minutes)
    out = run_page(monkeypatch, loader=lambda key: fresh_bars())
    if pick:
        out.selectbox[0].set_value(sorted(nse_industry.members())[0]).run()
        out.button(key="orb_run").click().run()
    return out


def test_the_page_shows_the_trade_and_what_is_missing(monkeypatch):
    """The +1.5R day with one missing minute: four figures and the warning."""
    asked = []

    def minutes(client, token, key, when, *, now):
        """Serve the invented day."""
        asked.append((key[:7], when))
        return day({**above("10:02", "15:29"), **UP, "15:10": (104, 104.2, 103, 103)}, drop=("11:00",))
    out = page(monkeypatch, minutes)
    shown = {m.label: (m.value, m.delta) for m in out.metric}
    assert not out.exception and shown["Side"] == ("long", "broke out 10:00") and shown["Out"] == ("104.00", "15:10, 15:10 exit") and shown["Result before costs"] == ("+2.36%", "+1.50 R")
    assert any("1 minute(s) are missing" in w.value for w in out.warning) and [a[0] for a in asked] == ["NSE_EQ|"]
    out.slider[0].set_value(100).run()
    assert "Result before costs" in {m.label for m in out.metric} and len(asked) == 1          # another tab's control does not wipe it
    out.selectbox(key="orb_minutes").set_value(30).run()
    assert "Result before costs" not in {m.label for m in out.metric}          # another range is another question


@pytest.mark.parametrize("answer, where, words", [(day(), "info", "no trade"), (day().iloc[:0], "info", "holiday"), (PermissionError("x"), "error", "rejected"), (RuntimeError("secret"), "error", "could not be read (RuntimeError)")])
def test_the_page_says_why_there_is_nothing(monkeypatch, answer, where, words):
    """No breakout, no bars, a rejected token, a failed read; no detail of the failure leaks."""
    def minutes(*args, **kw):
        """Answer or fail."""
        if isinstance(answer, Exception):
            raise answer
        return answer
    out = page(monkeypatch, minutes)
    assert not out.exception and any(words in x.value for x in getattr(out, where)) and not any("secret" in e.value for e in out.error)


@pytest.mark.parametrize("back, close, words", [(7, dt.time(23, 59, 59, 999999), "stop at 11:00"), (0, dt.time(0, 0), "stop at 11:00"), (0, dt.time(23, 59, 59, 999999), "so far today")])
def test_the_page_tells_a_finished_day_from_a_running_one(monkeypatch, back, close, words):
    """Prices up to 11:00: on a past day, or today after the close, they are incomplete; today before the close the day is still running."""
    monkeypatch.setattr(orb, "CLOSE", close)
    out = page(monkeypatch, lambda *a, **k: day(last="11:00"))
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).date()
    out.date_input(key="orb_day").set_value(today - dt.timedelta(days=back)).run()
    out.button(key="orb_run").click().run()
    assert not out.exception and any(words in x.value for x in out.info)


def test_nifty_has_no_replay(monkeypatch):
    """Its minutes are sealed: no button, no read."""
    out = page(monkeypatch, lambda *a, **k: pytest.fail("read"), pick=0)
    assert not out.exception and any("kept unread" in i.value for i in out.info) and "orb_run" not in [b.key for b in out.button]
