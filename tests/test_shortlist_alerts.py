"""Phone alerts of listed stocks: the rule reading by reading, the words, the storage before the message, and a whole day on an invented clock."""
import datetime as dt
import json
from contextlib import contextmanager

import pandas as pd
import pytest

import intraday_list as ten
import intraday_view as iv
import ranked_lists as rl
import shortlist_alerts as sa

DAY = dt.date(2026, 12, 24)          # a Thursday session
AT = dt.datetime(2026, 12, 24, 10, 15, tzinfo=iv.IST)          # an hour after the open


def readings(stock, prices, *, vwap=100.0, start=AT, every=60, volume=60_000, per=1000, late=None):
    """Feed one reading a minute; the day's rate is 1000 shares a minute, `per` from the first one on (`late`: {reading: shares since the one before})."""
    out = []
    for i, price in enumerate(prices):
        volume += (late or {}).get(i, per) if i else 0
        out += sa.step(stock, {"last": price, "vwap": vwap, "volume": float(volume)}, start + dt.timedelta(seconds=every * i))
    return out


def stock(side=1, edge=None):
    """A stock watched in one direction."""
    return sa.Stock("ABB", side, ("swing list",), edge)


@pytest.mark.parametrize("side, inside, past", [(1, 99.0, 101.0), (-1, 101.0, 99.0)])
def test_a_cross_is_told_once_at_the_second_reading_past_the_line(side, inside, past):
    """Six readings on the wrong side, then past it on three times the volume: told at the next reading, never again, not even after a new cross."""
    found = readings(stock(side), [inside] * 6 + [past] * 3 + [inside] + [past] * 4, per=3000)
    assert [(e["line"], e["at"], e["price"], e["level"], e["side"]) for e in found] == [("vwap", AT + dt.timedelta(minutes=7), past, 100.0, side)]
    assert found[0]["times"] == pytest.approx(15_000 / 5 / (66_000 / 62), rel=0.05) and found[0]["lists"] == ["swing list"]


def test_a_cross_against_the_list_or_a_single_reading_past_the_line_is_not_told():
    """A buy-side stock falling through, a stock that touches the line exactly, and one that is back at the next reading."""
    assert readings(stock(1), [101.0] * 6 + [99.0] * 4, per=3000) == [] and readings(stock(1), [99.0] * 6 + [100.0] * 4, per=3000) == []
    assert readings(stock(1), [99.0] * 6 + [101.0, 99.0] * 3, per=3000) == []


def test_a_stock_already_past_the_line_has_to_come_back_first():
    """What happened before the watch began is unknown."""
    assert readings(stock(1), [101.0] * 9, per=3000) == []
    assert len(readings(stock(1), [101.0] * 6 + [99.0] + [101.0] * 2, per=3000)) == 1


def test_the_first_fifteen_minutes_are_a_second_line():
    """Above the VWAP all along, then above the high of the range: only that is told. Without a range the stock is watched for its VWAP alone."""
    found = readings(stock(1, edge=105.0), [104.0] * 6 + [105.5] * 2, per=3000)
    assert [(e["line"], e["level"]) for e in found] == [("range", 105.0)] and readings(stock(1), [104.0] * 6 + [105.5] * 2, per=3000) == []
    assert [e["line"] for e in readings(stock(1, edge=100.5), [99.0] * 6 + [101.0] * 2, per=3000)] == ["vwap", "range"]


def test_the_volume_counts_up_to_five_minutes_after_the_cross():
    """Quiet at the cross (the day's own rate); a rush three minutes later is told then, a rush after more than five minutes is not until the price crosses again."""
    quiet = [99.0] * 6 + [101.0] * 12
    assert readings(stock(1), quiet) == []
    assert [e["at"] for e in readings(stock(1), quiet, late={9: 12_000})] == [AT + dt.timedelta(minutes=9)]
    assert [e["at"] for e in readings(stock(1), quiet, late={11: 12_000})] == [AT + dt.timedelta(minutes=11)]
    assert readings(stock(1), quiet, late={12: 12_000}) == []
    assert len(readings(stock(1), quiet + [99.0, 101.0, 101.0], late={12: 12_000, 18: 12_000})) == 1


def test_the_pace_compares_the_last_five_minutes_with_the_day_before_them():
    """60,000 shares in the first 60 minutes, then 10,000 in five: twice the rate. Under five minutes, a total that fell, nothing traded before, or a hole of over eight minutes: not known."""
    five = dt.timedelta(minutes=5)
    assert sa.pace([(AT, 60_000.0), (AT + five, 70_000.0)]) == pytest.approx(2.0)
    assert sa.pace([(AT, 1.0), (AT + dt.timedelta(minutes=1), 60_000.0), (AT + five + dt.timedelta(minutes=1), 70_000.0)]) == pytest.approx(10_000 / 5 / (60_000 / 61))
    assert sa.pace([(AT, 60_000.0)]) is None and sa.pace([(AT, 60_000.0), (AT + five - dt.timedelta(seconds=1), 90_000.0)]) is None
    assert sa.pace([(AT, 60_000.0), (AT + five, 59_999.0)]) is None and sa.pace([(AT, 0.0), (AT + five, 10.0)]) is None
    assert sa.pace([(AT, 60_000.0), (AT + dt.timedelta(minutes=8), 80_000.0)]) == pytest.approx(2.5) and sa.pace([(AT, 60_000.0), (AT + dt.timedelta(minutes=8, seconds=1), 90_000.0)]) is None
    opened = AT.replace(hour=9, minute=15)
    assert sa.pace([(opened, 10.0), (opened + five, 20.0)]) is None


@pytest.mark.parametrize("change, told", [(1.99, 0), (2.0, 1)])
def test_twice_the_rate_is_heavy(change, told):
    """The limit itself counts. 1000 a minute for 122 minutes, then `change` thousand a minute for five."""
    one = stock(1)
    start = AT.replace(hour=11, minute=15)
    for i in range(6):
        sa.step(one, {"last": 99.0, "vwap": 100.0, "volume": 122_000.0}, start + dt.timedelta(minutes=i))
    sa.step(one, {"last": 101.0, "vwap": 100.0, "volume": 122_000.0}, start + dt.timedelta(minutes=6))
    # five minutes before the last reading: 122 minutes after the open, 122,000 shares
    assert len(sa.step(one, {"last": 101.0, "vwap": 100.0, "volume": 122_000 + change * 5000}, start + dt.timedelta(minutes=7))) == told


def test_after_a_hole_the_stock_has_to_cross_again():
    """Three minutes without a reading are bridged, more are not."""
    for gap, told in ((180, 1), (181, 0)):
        one = stock(1)
        readings(one, [99.0] * 6, per=3000)
        later = AT + dt.timedelta(minutes=5, seconds=gap)
        found = readings(one, [101.0] * 3, start=later, volume=60_000 + 5 * 3000 + 9000, per=3000)
        assert len(found) == told


def event(**changes):
    """One alert."""
    return {"symbol": "M&M", "side": 1, "line": "vwap", "price": 3120.5, "level": 3111.0, "times": 2.64, "lists": ["swing list of 23 Dec", "ten o'clock list"], "at": AT} | changes


def test_an_alert_says_what_happened_and_is_stored_under_its_line_and_direction():
    """Both directions and both lines in words, and the row whose key keeps it unique."""
    assert sa.text(event()) == "M&M crossed above its average price of the day (3,111.00) at 10:15. Price 3,120.50, volume 2.6 times the day's pace. Buy side of: swing list of 23 Dec, ten o'clock list."
    assert sa.text(event(side=-1, line="range")).startswith("M&M went below its first 15 minutes (3,111.00) at 10:15.") and "Sell side of:" in sa.text(event(side=-1))
    row = sa.row(event(), DAY)
    assert (row["kind"], row["trade_date"], row["symbol"], row["key"], row["value"], row["observed_at"]) == ("alert", DAY, "M&M", "vwap up", 3120.5, AT)
    assert json.loads(row["detail"]) == {"level": 3111.0, "times": 2.64, "lists": ["swing list of 23 Dec", "ten o'clock list"]} and sa.row(event(side=-1, line="range"), DAY)["key"] == "range down"


def member(symbol, side="long"):
    """One list member."""
    return {"symbol": symbol, "side": side, "rank": 1, "score": 1.0, "price": 100.0}


def test_names_join_lists_by_direction():
    """One stock on two lists the same way is one entry; the other way round it is a second one. An older list says its day."""
    found = sa.names({"swing": (DAY - dt.timedelta(days=1), [member("ABB")]), "intraday": (DAY, [member("ABB"), member("TCS", "short")]), "futures": (DAY - dt.timedelta(days=1), [member("ABB", "short")])}, DAY)
    assert found == {("ABB", 1): ("ten o'clock list", "swing list of 23 Dec"), ("TCS", -1): ("ten o'clock list",), ("ABB", -1): ("futures list of 23 Dec",)}


class Repo:
    """A database that knows the lists stored by the clock's time and the alert rows; `broken` tables raise."""

    def __init__(self, clock, lists):
        """`lists`: {lane: (from which time, day, members)}."""
        self.clock, self.lists, self.rows, self.broken, self.asked = clock, lists, {}, set(), []

    @contextmanager
    def connect(self):
        """One connection; the cursor is the repository itself."""
        yield self

    cursor = connect

    def commit(self):
        """Nothing to do."""

    def ensure_schema(self):
        """The page's check."""

    def execute(self, sql, args=()):
        """The statements of the module."""
        self.found, self.rowcount = [], 0
        if "ranked_lists" in sql:
            if "lists" in self.broken:
                raise OSError("no database")
            self.asked.append((self.clock().time(), args))
            self.found = [(lane, day, members) for lane, (since, day, members) in self.lists.items() if self.clock().time() >= since]
        elif sql.startswith("INSERT"):
            if "facts" in self.broken:
                raise OSError("no database")
            for r in json.loads(args[0]):
                key = (r["kind"], r["trade_date"], r["symbol"], r["key"])
                self.rowcount += key not in self.rows
                self.rows.setdefault(key, r)
        elif "kind = 'alert'" in sql:
            self.found = sorted(((r["symbol"], r["key"], r["value"], r["detail"], dt.datetime.fromisoformat(r["observed_at"])) for r in self.rows.values() if r["trade_date"] == args[0].isoformat()),
                                key=lambda r: r[4], reverse=True)
        return self

    def fetchall(self):
        """The rows of the last statement."""
        return self.found


class Market:
    """An invented day: the clock moves only when the watch sleeps. ABB trades at 99 under an average of 100 and passes it at `cross` on four times the volume."""

    def __init__(self, start=dt.time(9, 25), cross=dt.time(11, 0), lists=None):
        """The day begins at `start`."""
        self.now = dt.datetime.combine(DAY, start, iv.IST)
        self.cross, self.sent, self.asked, self.minutes_asked, self.refuse, self.fail = cross, [], [], [], 0, lambda t: None
        eve = DAY - dt.timedelta(days=1)
        self.repo = Repo(lambda: self.now, lists if lists is not None else {"swing": (dt.time(0), eve, [member("ABB"), member("GONE")]), "intraday": (dt.time(10, 2), DAY, [member("TCS", "short"), member("ABB")])})
        self.bars_end = "09:30"

    def fetch(self, wanted):
        """Every wanted stock's quote."""
        t = self.now
        self.asked.append((t.time(), sorted(wanted)))
        if error := self.fail(t.time()):
            return {"read_at": t.timestamp(), "error": error}
        past = t.time() >= self.cross
        minutes = (t - t.replace(hour=9, minute=15, second=0)).total_seconds() / 60
        extra = max(0.0, (t - dt.datetime.combine(DAY, self.cross, iv.IST)).total_seconds() / 60 + 5) * 3000
        quote = {"last_price": 101.0 if past else 99.0, "net_change": 1.0, "average_price": 100.0, "volume": 1000 * minutes + extra, "last_trade_time": str(int(t.timestamp() * 1000)), "ohlc": {"open": 99.5, "high": 102.0, "low": 98.0}}
        return {"read_at": t.timestamp(), "quotes": {s: quote for s in wanted}}

    def minutes(self, symbol):
        """The bars of the morning: a range of 98 to 102."""
        self.minutes_asked.append((self.now.time(), symbol))
        index = pd.date_range("2026-12-24 09:15", f"2026-12-24 {self.bars_end}", freq="min")
        return pd.DataFrame({"Open": 99.0, "High": 102.0, "Low": 98.0, "Close": 99.0, "Volume": 1000.0}, index=index)

    def send(self, words):
        """The phone; the first `refuse` messages fail."""
        if self.refuse:
            self.refuse -= 1
            return False
        self.sent.append((self.now.time(), words))
        return True

    def sleep(self, seconds):
        """Time passes."""
        self.now += dt.timedelta(seconds=seconds)

    def watch(self):
        """The watch of this day."""
        return sa.Watch(self.repo, fetch=self.fetch, minutes=self.minutes, send=self.send, keys={"ABB": "NSE_EQ|A", "TCS": "NSE_EQ|T"}, clock=lambda: self.now, sleep=self.sleep)


def test_a_whole_day():
    """From 9:31 to 15:00: the start is said once, the ten o'clock list joins, the cross is stored and sent once with its lists, a name without a share code is left out, the lists are not asked for all day."""
    m = Market()
    out = m.watch().run()
    assert (m.asked[0][0].replace(microsecond=0), m.asked[0][1]) == (dt.time(9, 31), ["ABB"]) and m.asked[-1][0] < dt.time(15, 0) and m.asked[-1][1] == ["ABB", "TCS"] and m.now.time() >= dt.time(15, 0)
    assert [w.split(".")[0] for _, w in m.sent] == ["Watching 1 listed stocks from 09:31 until 15:00", "ABB crossed above its average price of the day (100"] and sa.TEN_LATER in m.sent[0][1]
    assert dt.time(11, 0) < m.sent[1][0] <= dt.time(11, 3) and "Buy side of: ten o'clock list, swing list of 23 Dec." in m.sent[1][1] and m.sent[1][1].endswith("\n\n" + sa.NOTE)
    assert out["stocks"] == 2 and out["alerts"] == 1 and out["rounds"] == len(m.asked) and "not_sent" not in out and "not_stored" not in out
    assert sorted(k[2:] for k in m.repo.rows) == [("*", "start"), ("ABB", "vwap up")]
    assert max(t for t, _ in m.repo.asked) < dt.time(10, 4) and m.repo.asked[0][1] == ("intraday", ten.VERSION, DAY, rl.VERSION, DAY - dt.timedelta(days=5), DAY)
    assert [s for _, s in m.minutes_asked] == ["ABB", "TCS"]
    sent, started = sa.read_page(m.repo, DAY)
    assert started.strftime("%H:%M") == "09:31" and sent.to_dict("records") == [{"time": f"{m.sent[1][0]:%H:%M}", "stock": "ABB", "what": "above VWAP", "price then": 101.0, "line": 100.0, "volume x pace": sent["volume x pace"].iloc[0], "on": "ten o'clock list, swing list of 23 Dec"}]
    assert sent["volume x pace"].iloc[0] >= sa.RUSH and sa.read_page(m.repo, DAY - dt.timedelta(days=1))[1] is None and sa.read_page(m.repo, DAY - dt.timedelta(days=1))[0].empty


def test_a_second_run_of_the_day_sends_nothing_twice():
    """It starts at 10:50 after the first broke off, sees the same cross, finds its row and stays quiet, the start message included."""
    first = Market()
    first.watch().run()
    second = Market(start=dt.time(10, 50))
    second.repo.rows = dict(first.repo.rows)
    out = second.watch().run()
    assert second.sent == [] and out["alerts"] == 0 and len(second.repo.rows) == 2 and [t for t, _ in second.repo.asked] == [dt.time(10, 50)]


def day_bars(end, cross="11:00", heavy=4000.0):
    """One-minute bars to `end`: 99 under the average, 104 from `cross` on, on `heavy` shares a minute instead of 1000."""
    index = pd.date_range("2026-12-24 09:15", f"2026-12-24 {end}", freq="min")
    price = [104.0 if t >= pd.Timestamp(f"2026-12-24 {cross}") else 99.0 for t in index]
    return pd.DataFrame({"Open": price, "High": [p + 2.0 for p in price], "Low": [p - 1.0 for p in price], "Close": price, "Volume": [heavy if p > 100 else 1000.0 for p in price]}, index=index)


def test_bars_give_the_crosses_a_reader_would_have_seen():
    """The cross of 11:00 is known at the close of its second heavy minute; before 9:31 nothing is told. The lines stay open, and bars without a trade say nothing."""
    one = stock(1, edge=100.0)
    found = sa.replay(one, day_bars("11:10"))
    assert {e["line"] for e in found} == {"vwap", "range"} and [f"{e['at']:%H:%M}" for e in found] == ["11:02", "11:02"] and one.replayed and not any(x.done for x in one.lines.values())
    assert sa.replay(stock(1, edge=100.0), day_bars("09:29", cross="09:24")) == []
    assert [f"{e['at']:%H:%M}" for e in sa.replay(stock(1, edge=100.0), day_bars("09:30", cross="09:28"))] == ["09:31", "09:31"]          # confirmed at 9:30, told at 9:31
    quiet = day_bars("09:40")
    quiet["Volume"] = 0.0
    assert sa.replay(stock(1), quiet) == []


def test_joining_quotes_to_bars_never_looks_like_a_rush():
    """The quotes count 500,000 shares of the opening auction that the bars leave out: the first reading adds nothing, the next ones count as usual."""
    one = stock(1)
    sa.replay(one, day_bars("10:59"))
    at = dt.datetime(2026, 12, 24, 11, 1, tzinfo=iv.IST)
    assert sa.step(one, {"last": 101.0, "vwap": 100.0, "volume": 606_000.0}, at) == [] and one.seen[-1][1] - one.seen[-2][1] == 0
    assert sa.step(one, {"last": 101.0, "vwap": 100.0, "volume": 607_000.0}, at + dt.timedelta(minutes=1)) == [] and one.seen[-1][1] - one.seen[-2][1] == 1000


@pytest.mark.parametrize("start, told", [(dt.time(11, 6), 2), (dt.time(11, 16), 2), (dt.time(11, 17), 0)])
def test_a_run_that_takes_over_tells_what_nobody_told(start, told):
    """The first run broke off before the crosses of 11:02. The next one finds them in the bars and tells them with their own time, up to 15 minutes late."""
    m = Market(start=start, cross=dt.time(23, 0))
    m.repo.rows["alert", DAY.isoformat(), "*", "start"] = {"trade_date": DAY.isoformat()}
    m.minutes = lambda symbol: day_bars((m.now - dt.timedelta(minutes=1)).strftime("%H:%M")) if symbol == "ABB" else day_bars("11:00", cross="23:00")
    m.watch().run()
    assert sum(words.count("ABB ") for _, words in m.sent) == told == sum(words.count("at 11:02.") for _, words in m.sent) and not any("TCS" in words for _, words in m.sent)
    again = Market(start=start, cross=dt.time(23, 0))
    again.repo.rows, again.minutes = m.repo.rows, m.minutes
    m.now = dt.datetime.combine(DAY, start, iv.IST)
    again.watch().run()
    assert again.sent == []


def test_a_name_is_not_told_for_the_time_before_it_was_listed():
    """A run that takes over at 9:58: the ten o'clock list joins at 10:02 with ABB, which crossed at 9:55. A run that takes over at 10:06 finds the same cross in the bars. Neither tells it; a swing name's is told."""
    def bars(m):
        """ABB crosses at 9:55."""
        return lambda symbol: day_bars((m.now - dt.timedelta(minutes=1)).strftime("%H:%M"), cross="09:55")
    listed = {"intraday": (dt.time(10, 2), DAY, [member("ABB")])}
    for start, lists, told in ((dt.time(9, 58), listed | {"swing": (dt.time(0), DAY - dt.timedelta(days=1), [member("TCS", "short")])}, 0), (dt.time(10, 6), listed, 0),
                               (dt.time(10, 6), {"swing": (dt.time(0), DAY - dt.timedelta(days=1), [member("ABB")])}, 2)):
        m = Market(start=start, cross=dt.time(23, 0), lists=lists)
        m.repo.rows["alert", DAY.isoformat(), "*", "start"] = {"trade_date": DAY.isoformat()}
        m.minutes = bars(m)
        m.watch().run()
        assert sum(words.count("ABB ") for _, words in m.sent) == told


def test_a_missed_cross_survives_a_failed_first_request():
    """The takeover's first request for ABB's minutes fails: the next round's answer still tells the crosses."""
    m = Market(start=dt.time(11, 6), cross=dt.time(23, 0), lists={"swing": (dt.time(0), DAY - dt.timedelta(days=1), [member("ABB")])})
    m.repo.rows["alert", DAY.isoformat(), "*", "start"] = {"trade_date": DAY.isoformat()}
    tries = []

    def minutes(symbol):
        """Fails once."""
        tries.append(symbol)
        if len(tries) == 1:
            raise OSError("no answer")
        return day_bars("11:06")
    m.minutes = minutes
    m.watch().run()
    assert len(tries) == 2 and sum(words.count("at 11:02.") for _, words in m.sent) == 2


def test_a_start_that_cannot_be_stored_still_tells_what_may_have_been_missed():
    """Whether an earlier run watched is not known then."""
    m = Market(start=dt.time(11, 6), cross=dt.time(23, 0))
    m.repo.broken = {"facts"}
    m.minutes = lambda symbol: day_bars("11:05") if symbol == "ABB" else day_bars("11:00", cross="23:00")
    m.watch().run()
    assert [w.split(" ")[0] for _, w in m.sent] == ["Watching", "ABB"]


def test_a_first_run_does_not_tell_the_past():
    """It starts late with nothing on record: the start is said, the crosses of 11:02 are not."""
    m = Market(start=dt.time(11, 6), cross=dt.time(23, 0))
    m.minutes = lambda symbol: day_bars("11:05") if symbol == "ABB" else day_bars("11:00", cross="23:00")
    m.watch().run()
    assert [w.split(" ")[0] for _, w in m.sent] == ["Watching"]


def test_a_failed_message_is_tried_once_more_and_then_counted():
    """One failure is repaired five seconds later; two leave the row and the count."""
    m = Market()
    m.refuse = 1
    assert "not_sent" not in m.watch().run() and len(m.sent) == 2
    m = Market()
    m.refuse = 2
    out = m.watch().run()
    assert out["not_sent"] == 1 and len(m.sent) == 1 and ("alert", DAY.isoformat(), "*", "start") in m.repo.rows


def test_an_alert_that_cannot_be_stored_is_sent_all_the_same():
    """The database fails after the lists were read."""
    m = Market()
    m.repo.broken = {"facts"}
    out = m.watch().run()
    assert len(m.sent) == 2 and out["not_stored"] == 2


def test_the_lists_are_asked_for_again_after_a_failure_at_ten():
    """The database is away from 10:00 to 10:05: the watch goes on and the list joins later. Without any list to begin with the failure ends the run."""
    m = Market()
    watch = m.watch()
    real, m.repo.execute = m.repo.execute, None

    def execute(sql, args=()):
        """Away for five minutes."""
        m.repo.broken = {"lists"} if dt.time(10, 0) <= m.now.time() < dt.time(10, 5) else set()
        return real(sql, args)
    m.repo.execute = execute
    assert watch.run()["stocks"] == 2 and any(t == dt.time(10, 5) for t, _ in m.repo.asked)
    m = Market()
    watch = m.watch()
    real_too, m.repo.execute = m.repo.execute, None

    def longer(sql, args=()):
        """Away from ten o'clock until after the last moment the list can come."""
        m.repo.broken = {"lists"} if dt.time(10, 0) <= m.now.time() < dt.time(10, 30) else set()
        return real_too(sql, args)
    m.repo.execute = longer
    assert watch.run()["stocks"] == 2 and [t.replace(second=0, microsecond=0) for t, _ in m.repo.asked if t > dt.time(10, 0)] == [dt.time(10, 30)]
    m = Market()
    m.repo.broken = {"lists"}
    with pytest.raises(OSError):
        m.watch().run()


def test_failed_readings_are_skipped_until_ten_in_a_row():
    """Nine failures are bridged, twice a day too, ten end the run; so does a rejected token at once."""
    m = Market()
    m.fail = lambda t: "HTTP_500" if t.hour in (12, 13) and t.minute < 9 else None
    assert m.watch().run()["alerts"] == 1
    m = Market()
    m.fail = lambda t: "HTTP_500" if t >= dt.time(12, 0) else None
    with pytest.raises(sa.NoWatch, match="10 readings failed"):
        m.watch().run()
    assert m.now.time() == dt.time(12, 9)
    m = Market()
    m.fail = lambda t: "AUTH_REQUIRED"
    with pytest.raises(sa.NoWatch, match="token"):
        m.watch().run()


def test_the_first_minutes_are_asked_for_three_times_at_most():
    """Bars that stop at 9:28 would give too small a range: refused, asked again, then left. The average price is still watched. A rejected token ends the run."""
    m = Market()
    m.bars_end = "09:28"
    assert m.watch().run()["alerts"] == 1 and [s for _, s in m.minutes_asked].count("ABB") == 3
    m = Market()
    watch = m.watch()
    m.bars_end = "09:29"
    watch.look_for_lists()
    watch.read_edges()
    assert watch.stocks["ABB", 1].edge == 102.0
    m = Market(start=dt.time(10, 30))
    watch = m.watch()
    watch.look_for_lists()
    watch.read_edges()
    assert watch.stocks["TCS", -1].edge == 98.0

    def rejected(symbol):
        """No token."""
        raise PermissionError("no")
    watch = Market().watch()
    watch.minutes = rejected
    with pytest.raises(sa.NoWatch, match="token"):
        watch.run()


def test_a_day_without_any_list_is_a_failure_after_the_ten_oclock_window():
    """Only the ten o'clock list: it is waited for. None at all: said after 10:20."""
    m = Market(lists={"intraday": (dt.time(10, 2), DAY, [member("ABB")])})
    assert m.watch().run()["alerts"] == 1 and sa.TEN_LATER not in m.sent[0][1]
    m = Market(lists={"swing": (dt.time(0), DAY - dt.timedelta(days=1), [member("ABB")])})
    assert m.watch().run()["alerts"] == 1 and dt.time(10, 20) < max(t for t, _ in m.repo.asked) <= dt.time(10, 22)          # the ten o'clock list never came
    m = Market(lists={})
    with pytest.raises(sa.NoWatch, match="no list"):
        m.watch().run()
    assert dt.time(10, 20) < m.now.time() <= dt.time(10, 22) and m.asked == []


def test_many_alerts_of_one_minute_go_in_messages_of_fifteen():
    """Seventeen stocks cross together."""
    many = [f"S{i:02d}" for i in range(17)]
    m = Market(lists={"swing": (dt.time(0), DAY - dt.timedelta(days=1), [member(s) for s in many])})
    watch = m.watch()
    watch.keys = {s: s for s in many}
    assert watch.run()["alerts"] == 17 and [w.count("crossed above") for _, w in m.sent] == [0, 15, 2] and all(len(w) < 4096 for _, w in m.sent)


@pytest.mark.parametrize("when, answer", [(dt.datetime(2026, 12, 24, 14, 59), True), (dt.datetime(2026, 12, 24, 15, 0), False), (dt.datetime(2026, 12, 25, 10, 0), False), (dt.datetime(2026, 12, 26, 10, 0), False)])
def test_there_is_nothing_to_watch_after_three_or_on_a_holiday(when, answer):
    """Christmas and a Saturday are closed."""
    assert sa.open_today(when.replace(tzinfo=iv.IST)) is answer


def test_an_unreviewed_year_is_refused():
    """No calendar, no guess."""
    with pytest.raises(sa.NoWatch, match="2031"):
        sa.open_today(dt.datetime(2031, 1, 2, 10, tzinfo=iv.IST))


ENV = {"DATABASE_URL": "postgres://x", "UPSTOX_ANALYTICS_TOKEN": "T", "TELEGRAM_BOT_TOKEN": "123456789:" + "A" * 35, "TELEGRAM_CHAT_ID": "-1001234567890"}


@pytest.mark.parametrize("result, code", [({"stocks": 1}, 0), ({"stocks": 1, "not_sent": 1}, 1), ({"stocks": 1, "not_stored": 1}, 1), (sa.NoWatch("x"), 1), (OSError("postgres://secret"), 1)])
def test_the_exit_code_tells_whether_the_day_was_whole(monkeypatch, capsys, caplog, result, code):
    """Counts are printed; a driver's words are not."""
    pytest.importorskip("run_failure_alert", reason="the job runs from main; the page's branch has no sender")
    import share_codes
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(sa, "open_today", lambda now: True)
    monkeypatch.setattr(share_codes, "read", lambda repo, today: {})

    def run(self):
        """The day's end."""
        if isinstance(result, Exception):
            raise result
        return result
    monkeypatch.setattr(sa.Watch, "run", run)
    assert sa.main([]) == code and "secret" not in caplog.text + capsys.readouterr().out


def test_settings_are_needed_and_a_closed_day_is_quiet(monkeypatch, capsys):
    """Each missing setting: 2. A closed market: 0 and no database."""
    pytest.importorskip("run_failure_alert", reason="the job runs from main; the page's branch has no sender")
    for missing in ENV:
        for name, value in ENV.items():
            monkeypatch.setenv(name, "" if name == missing else value)
        assert sa.main([]) == 2
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(sa, "open_today", lambda now: False)
    assert sa.main([]) == 0 and capsys.readouterr().out == ""
