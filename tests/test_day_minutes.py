"""The day in quarter hours on invented candles."""
import datetime as dt
from contextlib import contextmanager

import numpy as np
import pandas as pd
import pytest

import day_minutes as dm
import technical_indicators as ti

DAY = dt.date(2026, 12, 30)


def flat(price, volume=100.0):
    """A candle that did not move."""
    return (price, price, price, price, volume)


def test_quarters_first_range_and_money():
    """The last trade of each finished quarter; a quarter without a trade keeps the price; the running one is not there; no opening minute: no first range."""
    bars = {"A": {0: flat(100), 14: (100, 102, 99, 101, 10), 15: flat(103), 46: flat(105)}, "B": {20: flat(50)}, "C": {}}
    a, b = dm.make(bars, 47)
    assert a == {"s": "A", "q": [101, 103, 103], "r": [102, 99], "f": round(dm.flow(bars["A"], 45), 2)} and b["q"] == [None, 50, 50] and b["r"] is None and dm.make(bars, 14) == []
    assert len(dm.make({"A": {m: flat(1) for m in range(375)}}, 400)[0]["q"]) == 25


def test_the_money_by_hand():
    """Closed at its high: all of it bought; at the low: sold; in the middle and without a range: nothing; only the minutes before."""
    up, down, middle = (90, 100, 90, 100, 1e6), (100, 100, 90, 90, 1e6), (95, 100, 90, 95, 1e6)
    assert dm.flow({0: up}, 1) == pytest.approx(1e6 * 290 / 3 / 1e7) and dm.flow({0: down}, 1) == pytest.approx(-1e6 * 280 / 3 / 1e7) and dm.flow({0: middle, 1: flat(5), 2: up}, 2) == 0


def test_the_rsi_is_the_known_one():
    """The figure of a chart after enough values; none for few or for a flat price."""
    values = list(100 * np.exp(np.cumsum(np.random.default_rng(2).normal(0, 0.003, 150))))
    assert dm.rsi(values) == pytest.approx(float(ti.rsi(pd.Series(values), 14).iloc[-1]), abs=0.5) and dm.rsi(values[:dm.LEAST - 1]) is None and dm.rsi([5.0] * 60) is None


def before(day):
    """The weekday before."""
    return (pd.Timestamp(day) - pd.offsets.BDay()).date()


def stored(days, start=100.0, **today):
    """Whole days that rise a little each quarter, the newest first; `today` changes the newest."""
    out, price, when = {}, start, [DAY]
    while len(when) < days:
        when.append(before(when[-1]))
    for day in reversed(when):
        out[day] = {"A": {"s": "A", "q": [round(price := price + (0.2 if k % 3 else -0.1), 2) for k in range(25)], "r": [price, price - 1], "f": 3.0}}
    out[DAY]["A"] |= today
    return dict(sorted(out.items(), reverse=True))


def test_the_figures_of_a_running_day():
    """Since 10:15 and 14:45, the first quarter, the money; the hourly RSI needs more days than the short one."""
    days = stored(3, q=[100.0, 101.0, 102.0, 103.0, 104.0])
    got = dm.figures(days, DAY, before, {"A": 106.09})["A"]
    assert got["from1015"] == pytest.approx(3.0) and got["from1445"] is None and got["first"] == days[DAY]["A"]["r"] and got["money"] == 3.0 and got["rsi15"] > 50 and got["rsi60"] is None and dm.reaches(days, DAY) == 75
    whole = [p for d in sorted(days) for p in days[d]["A"]["q"]] + [106.09]
    assert got["rsi15"] == pytest.approx(dm.rsi(whole))
    long = stored(9)
    price = long[DAY]["A"]["q"][-1]
    hours = [p for d in sorted(long) for k, p in enumerate(long[d]["A"]["q"], 1) if k % 4 == 0 or k == 25]
    assert len(hours) == 63 and dm.figures(long, DAY, before, {"A": price})["A"]["rsi60"] == pytest.approx(dm.rsi(hours)) and dm.figures(long, DAY, before, {"A": price})["A"]["from1445"] is not None


def test_days_that_do_not_follow_each_other_are_not_joined():
    """A missing day ends the row; so does a split; before the first quarter of the day the days before still count; a stock never stored has nothing."""
    days = stored(4)
    gap = {d: v for d, v in days.items() if d != before(DAY)}
    price = days[DAY]["A"]["q"][-1]
    assert dm.figures(gap, DAY, before, {"A": price})["A"]["rsi15"] is None and dm.figures(days, DAY, before, {"A": price})["A"]["rsi15"] is not None
    assert dm.figures({d: v for d, v in days.items() if d != DAY}, DAY, before, {"A": price})["A"] == {"rsi15": pytest.approx(dm.rsi([p for d in sorted(days) if d != DAY for p in days[d]["A"]["q"]] + [price])), "rsi60": None, "from1015": None, "from1445": None, "first": None, "money": None}
    halved = {d: {"A": v["A"] | {"q": [p / 2 for p in v["A"]["q"]]}} if d == DAY else v for d, v in days.items()}
    assert dm.figures(halved, DAY, before, {"A": price / 2})["A"]["rsi15"] is None
    assert dm.figures(days, DAY, before, {"Z": 5.0})["Z"]["rsi15"] is None and dm.reaches({}, DAY) == 0


def test_storing_never_stops_anything_and_reading_gives_the_days(caplog):
    """Written as one row of the day; nothing to write; a fault is only a line without its text."""
    class Repo:
        """Keeps what is written."""
        done, bad = [], False

        @contextmanager
        def connect(self):
            """Itself."""
            yield self
        cursor = connect

        def commit(self):
            """Noted."""
            self.done.append("commit")

        def execute(self, sql, values):
            """Noted, or a fault."""
            if self.bad:
                raise OSError("secret")
            self.done.append((sql, values))
            return self

        def fetchall(self):
            """One day."""
            return [(DAY, [{"s": "A", "q": [1.0], "r": None, "f": 0.0}])]
    repo, bars = Repo(), {"A": {0: flat(100)}}
    assert dm.store(repo, DAY, bars, 15) and repo.done[0][0] == dm.KEEP_SQL and repo.done[0][1][:2] == (DAY, "quarter_hours") and repo.done[1] == "commit" and not dm.store(repo, DAY, {}, 15)
    assert dm.read(repo, DAY)[DAY]["A"]["q"] == [1.0]
    repo.bad = True
    assert not dm.store(repo, DAY, bars, 15) and "OSError" in caplog.text and "secret" not in caplog.text
