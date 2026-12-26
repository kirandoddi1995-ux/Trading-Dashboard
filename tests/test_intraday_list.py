"""PREREG6: the ten o'clock score, list, result and verdict on invented numbers worked out by hand."""
import datetime as dt
import json
from contextlib import contextmanager

import numpy as np
import pandas as pd
import pytest

import intraday_list as il
import intraday_view as iv
import ranked_lists as rl

DAY = dt.date(2026, 12, 24)          # a Thursday session
AT = dt.datetime(2026, 12, 24, 10, 2, 5, tzinfo=iv.IST)
N = 160


def quote(i, *, traded=dt.datetime(2026, 12, 24, 10, 1, tzinfo=iv.IST), **changes):
    """Stock i of N: the higher i, the further up on the day, above its average price and in its range. Previous close 100, range 90 to 120; everybody trades the same rupees."""
    last = 100.0 + i / 10
    out = {"instrument_token": f"K{i}", "last_price": last, "net_change": last - 100.0, "average_price": 100.0, "volume": 1000, "last_trade_time": str(int(traded.timestamp() * 1000)), "ohlc": {"open": 100.0, "high": 120.0, "low": 90.0}}
    return {**out, **changes}


NAMES = [f"S{i:03d}" for i in range(N)]
QUOTES = {n: quote(i) for i, n in enumerate(NAMES)}
NORMAL = {n: 1e6 for n in NAMES}


def ranked(quotes=None, names=NAMES, normal=None, calendar=None, at=AT):
    """`il.ranked` with this file's stocks."""
    return il.ranked(names, {**QUOTES, **(quotes or {})}, NORMAL if normal is None else normal, calendar or {}, at)


def test_the_score_is_the_mean_of_three_percentile_ranks():
    """The weakest on all three counts scores 0, the strongest 100, the middle in between; a stock last on one count and first on two scores two thirds."""
    rows = ranked()
    assert rows["score"].iloc[0] == 0 and rows["score"].iloc[-1] == 100 and rows["score"].iloc[53] == pytest.approx(100 / 3) and rows["score"].is_monotonic_increasing and len(rows) == N
    odd = ranked({NAMES[-1]: quote(N - 1, average_price=119.0)})          # first on change and range, last against its average price
    assert odd["score"].iloc[-1] == pytest.approx(200 / 3)
    tied = ranked({NAMES[1]: quote(0)})
    assert tied["score"].iloc[0] == tied["score"].iloc[1] == pytest.approx(0.5 / 159 * 100)


@pytest.mark.parametrize("changes, normal, calendar", [
    ({"traded": AT - dt.timedelta(minutes=5, seconds=1)}, NORMAL, {}),
    ({"traded": AT + dt.timedelta(minutes=1, seconds=1)}, NORMAL, {}),
    ({"ohlc": {"open": 100.0, "high": 100.3, "low": 90.0}}, NORMAL, {}),          # last 0.7% above the high: a bad quote
    ({"ohlc": {"open": 120.1, "high": 121.0, "low": 90.0}}, NORMAL, {}),
    ({"ohlc": {"open": 79.9, "high": 120.0, "low": 79.0}}, NORMAL, {}),
    ({"last_price": 100.0, "net_change": 1.0, "ohlc": {"open": 100.0, "high": 100.0, "low": 100.0}}, NORMAL, {}),
    ({}, {n: 1e6 for n in NAMES if n != "S010"}, {}),
    ({}, NORMAL, {"S010": [["2026-12-24", "Bonus 1:1"]]}), ({}, NORMAL, {"S010": [["2026-12-24", "Dividend - Rs 1 Per Share"], ["2026-12-24", "Demerger"]]}),
])
def test_a_stock_that_fails_a_check_is_left_out(changes, normal, calendar):
    """Stale by a second, dated too far ahead, a price outside its range, an open 20.1% away either way, no range at all, no normal day, a new price basis: each leaves only that stock out."""
    rows = ranked({"S010": quote(10, **changes)}, normal=normal, calendar=calendar)
    assert len(rows) == N - 1 and "S010" not in rows.index


def test_a_stock_on_the_edge_of_a_check_stays():
    """Traded exactly five minutes ago, an open exactly 20% away, a plain dividend today, a bonus yesterday or tomorrow."""
    calendar = {"S010": [["2026-12-24", "Dividend - Rs 1 Per Share"], ["2026-12-23", "Bonus 1:1"], ["2026-12-25", "Demerger"]]}
    changes = {"traded": AT - dt.timedelta(minutes=5), "ohlc": {"open": 120.0, "high": 120.0, "low": 90.0}}
    assert "S010" in ranked({"S010": quote(10, **changes)}, calendar=calendar).index
    assert "S010" in ranked({"S010": quote(10, traded=AT + dt.timedelta(minutes=1))}).index          # traded while the answer was on its way


def test_too_many_left_out_or_too_few_ranked_makes_no_list():
    """160 stocks: 16 without a normal day would be 10% but leaves 144, under 150. 200 stocks: 20 left out is allowed, 21 is not."""
    assert len(ranked(normal={n: 1e6 for n in NAMES[10:]})) == 150
    with pytest.raises(rl.NoList, match="11 of 160"):
        ranked(normal={n: 1e6 for n in NAMES[11:]})
    more = {f"T{i:03d}": quote(i) for i in range(40)}
    names = [*NAMES, *more]
    assert len(ranked(more, names=names, normal={n: 1e6 for n in names[20:]})) == 180
    with pytest.raises(rl.NoList, match="21 of 200"):
        ranked(more, names=names, normal={n: 1e6 for n in names[21:]})


def test_the_list_comes_from_the_busiest_third_only():
    """160 stocks: the third is 54. S000 to S053 trade twice their normal: the best ten of those are S053 down, though a hundred others score higher; the weakest are S000 up."""
    rows = ranked(normal={n: 5e5 if i < 54 else 1e6 for i, n in enumerate(NAMES)})
    out = il.members(rows)
    assert [m["symbol"] for m in out if m["side"] == "long"] == NAMES[53:43:-1] and [m["symbol"] for m in out if m["side"] == "short"] == NAMES[:10] and [m["rank"] for m in out] == [*range(1, 11)] * 2
    assert out[0]["price"] == pytest.approx(105.3) and il.pool({"B": 1.0, "A": 1.0, "C": 2.0, "D": 0.5}) == ["C", "A"]


def test_the_clock_and_the_calendar_decide():
    """10:00:00 to 10:15:00 of a regular session. A holiday, a weekend and a special session are quiet; a year without a calendar is not."""
    for good in (dt.time(10, 0), dt.time(10, 15)):
        il.in_window(dt.datetime.combine(DAY, good, tzinfo=iv.IST))
    il.in_window(dt.datetime(2026, 12, 24, 4, 32, tzinfo=dt.timezone.utc))
    for bad in (dt.time(9, 59, 59), dt.time(10, 15, 1)):
        with pytest.raises(rl.NoList, match="outside 10:00 to 10:15") as caught:
            il.in_window(dt.datetime.combine(DAY, bad, tzinfo=iv.IST))
        assert not isinstance(caught.value, il.Holiday)
    for closed in (dt.date(2026, 12, 25), dt.date(2026, 12, 26)):
        with pytest.raises(il.Holiday):
            il.in_window(dt.datetime.combine(closed, dt.time(10, 5), tzinfo=iv.IST))
    with pytest.raises(rl.NoList, match="does not cover 2031") as caught:
        il.in_window(dt.datetime(2031, 1, 6, 10, 5, tzinfo=iv.IST))
    assert not isinstance(caught.value, il.Holiday)


def bars(start="10:00", end="15:29", *, opens=100.0, late=None, day=DAY):
    """One-minute bars at one price, or `late` from 15:00 on; a close is one above its open."""
    index = pd.date_range(f"{day} {start}", f"{day} {end}", freq="min")
    price = pd.Series(opens, index=index, dtype=float)
    if late is not None:
        price[index >= pd.Timestamp(f"{day} 15:00")] = late
    return pd.DataFrame({"Open": price, "Close": price + 1.0})


def test_a_trade_enters_two_minutes_later_and_leaves_at_three():
    """Seen at 10:02:05: the first bar is 10:05. In at its open, out at the 15:00 open. The next bar within 5 minutes will do; later than that there is no trade."""
    b = bars(opens=50.0, late=110.0)
    b.loc[f"{DAY} 10:05", "Open"] = 100.0
    assert il.trade(b, AT) == pytest.approx(10.0) and il.trade(b, AT.replace(second=0)) == pytest.approx(120.0)          # seen on the minute: the 10:04 bar
    assert il.trade(bars("10:10", late=110.0), AT) == pytest.approx(10.0) and il.trade(bars("10:11", late=110.0), AT) is None
    assert il.trade(None, AT) is None and il.trade(bars().iloc[:0], AT) is None
    assert il.trade(b, AT.astimezone(dt.timezone.utc)) == pytest.approx(10.0)


def test_an_entered_stock_that_stops_trading_keeps_its_last_price():
    """Locked from 11:00: out at the last close, 101. No bar at 15:00 but one at 15:07: out at that open."""
    assert il.trade(bars(end="11:00"), AT) == pytest.approx(1.0)
    b = bars(late=90.0)
    assert il.trade(b[(b.index < f"{DAY} 15:00") | (b.index >= f"{DAY} 15:07")], AT) == pytest.approx(-10.0)


def stored_day(count=30):
    """A stored row of `count` stocks, the higher the busier for the first ten: 5 a side."""
    names = NAMES[:count]
    return {"observed_at": AT, "universe": [[n, float(i), 2.0 if i < count / 3 else 1.0] for i, n in enumerate(names)],
            "members": [{"symbol": n, "side": "long"} for n in names[5:10]] + [{"symbol": n, "side": "short"} for n in names[:5]]}


def test_a_day_gives_the_spread_and_the_two_rank_correlations():
    """Stock i returns i %: buy side 5..9 mean 7, sell side 0..4 mean 2: 5. Order perfect: 1 and 1. With the busiest ten turned round: their own correlation is -1."""
    row = stored_day()
    good = {n: bars(late=100.0 + i) for i, n in enumerate(NAMES[:30])}
    assert il.day_result(row, good) == pytest.approx({"list": 5.0, "score": 1.0, "busiest": 1.0})
    turned = good | {n: bars(late=109.0 - i) for i, n in enumerate(NAMES[:10])}
    out = il.day_result(row, turned)
    assert out["list"] == pytest.approx(-5.0) and out["busiest"] == pytest.approx(-1.0) and 0.8 < out["score"] < 1


def test_a_day_with_too_few_entries_has_no_result():
    """5 a side: 4 entered is 80%, 3 is not. Of the 30 ranked, 24 must be entered."""
    row, good = stored_day(), {n: bars(late=100.0 + i) for i, n in enumerate(NAMES[:30])}
    assert il.day_result(row, {k: v for k, v in good.items() if k != "S005"})["list"] == pytest.approx(7.5 - 2.0)
    assert il.day_result(row, {k: v for k, v in good.items() if k not in ("S005", "S006")}) is None and il.day_result(row, {k: v for k, v in good.items() if k not in ("S000", "S001")}) is None
    assert il.day_result(row, dict(list(good.items())[:24])) is not None and il.day_result(row, dict(list(good.items())[:23])) is None


def days(count, gross, score=0.1, noise=0.0):
    """`count` results around the given means."""
    wave = np.where(np.arange(count) % 2 == 0, noise, -noise)
    return [{"list": gross + w, "score": score + w / 10, "busiest": 0.3} for w in wave]


def test_nothing_but_a_count_before_125_days_and_no_verdict_before_250():
    """124: a count. 125 to 249: the means of the first 125, described."""
    assert il.verdict(days(124, 5.0)) == {"status": "COUNTING", "days": 124, "needed": 125}
    out = il.verdict(days(125, 1.0) + days(124, 99.0))
    assert out == il.verdict(days(125, 1.0)) == {"status": "DESCRIBED", "days": 125, "mean": pytest.approx({"list": 0.6, "score": 0.1, "busiest": 0.3})}


def test_the_verdict_needs_double_the_cost_and_a_reversal_ignores_it():
    """After 0.40 a gross mean of 1.0 is an edge; 0.75 keeps nothing at double cost; 0.1 shows nothing although costs make it a loss; -0.1 is a reversal, but not when the days swing by 8. Only the first 250 days count."""
    def told(*a, **kw):
        """The list's verdict."""
        return il.verdict(days(250, *a, **kw) + days(50, -50.0, -1.0))["status"]["list"]
    assert [told(1.0), told(0.75), told(0.81), told(0.1), told(-0.1), told(-0.1, noise=8.0)] == ["EDGE", "NOT SHOWN", "EDGE", "NOT SHOWN", "REVERSED", "NOT SHOWN"]
    scores = [il.verdict(days(250, 1.0, s))["status"]["score"] for s in (0.05, 0.0, -0.05)]
    assert scores == ["SHOWN", "NOT SHOWN", "REVERSED"]
    assert il.verdict(days(250, 1.0))["interval"]["list"] == pytest.approx((0.6, 0.6))


def test_the_shared_bootstrap_is_the_one_the_other_lists_use():
    """The interval widens to the worst block length and repeats exactly for one seed."""
    x = np.concatenate([np.full(100, 1.0), np.full(100, -1.0)])
    narrow, wide = rl.interval(x, (1,), 5), rl.interval(x, (1, 50), 5)
    assert wide[0] < narrow[0] < 0 < narrow[1] < wide[1] and rl.interval(x, (1,), 5) == narrow


class Repo:
    """Answers the calendar read, keeps the inserts."""

    def __init__(self, calendar=({},)):
        """`calendar`: the rows of the ex-date query."""
        self.calendar, self.sql, self.commits, self.rowcount = calendar, [], 0, 1

    @contextmanager
    def connect(self):
        """One connection."""
        yield self

    def cursor(self):
        """The same object serves as the cursor."""
        return self.connect()

    def execute(self, sql, params=()):
        """Remember what was run."""
        self.sql.append((sql, params))
        return self

    def fetchall(self):
        """The calendar rows."""
        return [(c,) for c in self.calendar]

    def commit(self):
        """Count commits."""
        self.commits += 1


@pytest.fixture
def morning(monkeypatch):
    """10:02:05 on the session day; the stored names hold an index and a stock without a share code. Returns (build, the repository, what was asked)."""
    class Clock(dt.datetime):
        """A settable clock."""
        moment = AT

        @classmethod
        def now(cls, tz=None):
            """The set moment."""
            return cls.moment.astimezone(tz)
    monkeypatch.setattr(il.dt, "datetime", Clock)
    monkeypatch.setattr(iv, "read_stored", lambda repo, today: {"stocks": ["NIFTY", *NAMES, "OUTSIDE"], "normal": NORMAL})
    asked = []

    def run(answers=None, repo=None):
        """`build` with prepared answers (a list, served in order)."""
        queue = list(answers or [{"read_at": AT.timestamp(), "quotes": QUOTES}])
        repo = repo or Repo()
        out = il.build(repo, fetch=lambda keys: asked.append(keys) or queue.pop(0), members_now={n: {"isin": f"INE{n}"} for n in NAMES}, pause=0)
        return out, repo
    return run, asked, Clock


def test_a_morning_stores_one_row_with_every_score(morning):
    """One request for the 160 members only; the row holds the lane, version, day, 20 names, 160 scores and the moment of the prices. The log line has counts only."""
    run, asked, _ = morning
    out, repo = run()
    assert len(asked) == 1 and list(asked[0]) == NAMES and asked[0]["S003"] == "NSE_EQ|INES003" and repo.commits == 1
    assert repo.sql[0][1] == (DAY - dt.timedelta(days=5), DAY)
    sql, (lane, version, day, members, universe, at) = repo.sql[-1]
    assert sql == rl.INSERT_SQL and (lane, version, day, at) == ("intraday", "prereg6-v1", DAY, AT) and len(json.loads(members)) == 20 and json.loads(universe)[-1] == ["S159", 100.0, 1.0] and len(json.loads(universe)) == 160
    assert out == {"day": "2026-12-24", "read_at": "10:02:05", "ranked": 160, "left_out": 0, "stored": True}
    again = Repo()
    again.rowcount = 0
    assert run(repo=again)[0]["stored"] is False


def test_the_stored_row_gives_back_the_same_busiest_third(morning):
    """Two stocks whose activity differs in the sixth decimal sit on either side of the cut: read back from the row, the third is still the one the list was made from."""
    run, _, _ = morning
    close = {n: quote(i, volume=2000 if i < 53 else 1000) for i, n in enumerate(NAMES)} | {"S100": quote(100, volume=1000.01)}
    _, repo = run([{"read_at": AT.timestamp(), "quotes": close}])
    universe = json.loads(repo.sql[-1][1][4])
    rows = ranked(close)
    third = il.pool({s: busy for s, _, busy in universe})
    assert third == il.pool(rows["busy"].to_dict()) and third[-1] == "S100" and len(third) == 54


def test_a_failed_request_is_repeated_and_a_rejected_token_is_not(morning):
    """Two failures, then an answer: a list. Four failures: none. A rejected token: one request only."""
    run, asked, _ = morning
    bad = {"read_at": 0.0, "error": "HTTP_503"}
    assert run([bad, bad, {"read_at": AT.timestamp(), "quotes": QUOTES}])[0]["ranked"] == 160 and len(asked) == 3
    for answers, count, code in (([bad] * 5, 4, "HTTP_503"), ([{"read_at": 0.0, "error": "AUTH_REQUIRED"}] * 5, 1, "AUTH_REQUIRED")):
        asked.clear()
        with pytest.raises(rl.NoList, match=code):
            run(answers)
        assert len(asked) == count


def test_nothing_is_asked_or_stored_outside_the_window_or_without_a_calendar(morning):
    """09:59 and a holiday: no request. No ex-date calendar: no request. Quotes read a second too late: asked, not stored."""
    run, asked, clock = morning
    repo = Repo()
    for moment in (AT.replace(hour=9), dt.datetime(2026, 12, 25, 10, 5, tzinfo=iv.IST)):
        clock.moment = moment
        with pytest.raises(rl.NoList):
            run(repo=repo)
    clock.moment = AT
    with pytest.raises(rl.NoList, match="calendar is stored"):
        run(repo=Repo(calendar=()))
    assert asked == [] and repo.sql == []
    with pytest.raises(rl.NoList, match="10:15:01"):
        run([{"read_at": AT.replace(minute=15, second=1).timestamp(), "quotes": QUOTES}], repo)
    assert not any(sql == rl.INSERT_SQL for sql, _ in repo.sql) and repo.commits == 0


def test_the_command_tells_a_holiday_from_a_missing_list_and_shows_no_secret(monkeypatch, capsys, caplog):
    """No settings: 2. Holiday: 0. No list, or a database error: 1, and the address stays out of the log. A list: 0 and counts."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("UPSTOX_ANALYTICS_TOKEN", raising=False)
    assert il.main([]) == 2
    monkeypatch.setenv("DATABASE_URL", "postgresql://hidden")
    assert il.main([]) == 2
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "secret")
    monkeypatch.setattr("share_codes.read", lambda repo, today: {})
    seen = {}

    def answer(result):
        """Make `build` raise or return `result`."""
        def build(repo, *, fetch, members_now):
            """Check what it is given, then answer."""
            seen["repo"], seen["fetch"] = repo.ensure_schema(), fetch
            if isinstance(result, Exception):
                raise result
            return result
        monkeypatch.setattr(il, "build", build)
        return il.main([])
    assert [answer(r) for r in (il.Holiday("closed"), rl.NoList("x"), RuntimeError("postgresql://hidden"), {"ranked": 1})] == [0, 1, 1, 0]
    assert json.loads(capsys.readouterr().out) == {"ranked": 1} and "hidden" not in caplog.text and "secret" not in caplog.text
    monkeypatch.setattr(iv, "fetch", lambda token, keys: (token, keys))
    assert seen["fetch"]({"A": "K"}) == ("secret", {"A": "K"})


def test_the_page_reads_the_newest_list_read_only():
    """Checks first, READ ONLY, one SELECT for this version; None without a list."""
    class Page(Repo):
        """A repository with a description and one stored row, or none."""
        description = [("list_date",), ("days",)]
        found = [(DAY, 3)]

        def ensure_schema(self):
            """Remember the check."""
            self.sql.append("checked")

        def fetchall(self):
            """The stored rows."""
            return self.found
    repo = Page()
    assert il.read_page(repo) == {"list_date": DAY, "days": 3} and repo.sql == ["checked", ("SET TRANSACTION READ ONLY", ()), (il.PAGE_SQL, ("prereg6-v1",))]
    repo.found = []
    assert il.read_page(repo) is None and il.PAGE_SQL.startswith("SELECT")
