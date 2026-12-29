"""The day's lists on invented prices: every level comes from the days before, nothing hides behind a split, and nothing is averaged."""
import datetime as dt
import inspect

import numpy as np
import pandas as pd
import pytest

import day_lists as dl

DAYS = pd.bdate_range(end="2026-12-29", periods=300)
LAST = DAYS[-1].date()


def bars(close, o=None, spread=0.5, volume=1e5):
    """One stock's daily bars from its closes."""
    c = np.asarray(close, dtype=float)
    o = np.r_[c[0], c[:-1]] if o is None else np.asarray(o, dtype=float)
    return pd.DataFrame({"Open": o, "High": np.maximum(o, c) + spread, "Low": np.minimum(o, c) - spread, "Close": c, "Volume": np.broadcast_to(np.asarray(volume, dtype=float), c.shape).copy()}, index=DAYS[-len(c):])


def lists(b, day=LAST):
    """The lists of one stock on one day."""
    return dl.one(b).get(day, {"l": {}})["l"]


def wave(n=300):
    """A price that swings between 98 and 102."""
    return 100 + 2 * np.sin(np.arange(n) / 3.0)


def test_a_new_high_is_measured_against_the_days_before():
    """Above every high of the year before, the level is that high; one paisa less is none; the low is the mirror."""
    c = wave()
    top = float((np.maximum(np.r_[c[0], c[:-1]], c) + 0.5)[-253:-1].max())
    c[-1] = top + 0.01
    found = lists(bars(c))
    assert found["high"] == pytest.approx(top, abs=0.01) and found["up"] <= found["high"] and "low" not in found
    c[-1] = top - 0.01
    assert "high" not in lists(bars(c))
    c[-1] = 90.0
    found = lists(bars(c))
    assert "low" in found and "down" in found and "high" not in found


def test_a_break_counts_on_its_first_day_only():
    """Two closes above the month: the second day is no new break, but still a high."""
    c = wave()
    c[-2], c[-1] = 104.0, 106.0
    b = bars(c)
    assert "up" in lists(b, DAYS[-2].date()) and "up" not in lists(b) and "high" in lists(b)


def test_trading_gaps_and_rsi():
    """Three times the usual rupees; 2% above or below the last close at the open, with that close as the level; one-sided days."""
    c, v = wave(), np.full(300, 1e5)
    v[-1] = 3.1e5
    assert lists(bars(c, volume=v))["busy"] == pytest.approx(3.1, rel=0.05)
    v[-1] = 2.5e5
    assert "busy" not in lists(bars(c, volume=v))
    o = np.r_[c[0], c[:-1]]
    o[-1] = c[-2] * 1.021
    assert lists(bars(c, o))["gap_up"] == round(c[-2], 2) and "gap_down" not in lists(bars(c, o))
    o[-1] = c[-2] * 0.979
    assert lists(bars(c, o))["gap_down"] == round(c[-2], 2)
    up, down = np.r_[wave(260), np.linspace(101, 115, 40)], np.r_[wave(260), np.linspace(99, 85, 40)]
    assert lists(bars(up))["hot"] > 70 and lists(bars(down))["cold"] < 30


def test_a_split_is_no_crash():
    """Half the price overnight, not put right by the provider: on no list that day, on no yearly list after it; the month's lists come back after a month."""
    c = np.r_[wave(260), wave(40) / 2]
    b = bars(c)
    assert not lists(bars(c[:261]).set_axis(DAYS[-261:]))
    c[-1] = 60.0
    found = lists(bars(c))
    assert "up" in found and "high" not in found and b.index[-1] == DAYS[-1]


def test_a_split_does_not_haunt_the_rsi():
    """A month after a split that was not put right, a stock that swings as before is not called oversold."""
    assert "cold" not in lists(bars(np.r_[wave(260), wave(24) / 2]).set_axis(DAYS[-284:])) and "cold" not in lists(bars(np.r_[wave(260), wave(30) / 2]).set_axis(DAYS[-290:]))


def test_a_young_stock_and_a_day_without_trade():
    """100 days of history: the month's lists, no year. A day without volume, or without the stock, puts it on no list."""
    c = wave(100)
    c[-1] = 110.0
    found = lists(bars(c))
    assert "up" in found and "high" not in found and dl.one(bars(c[-15:])) == {}
    silent = bars(c, volume=np.r_[np.full(99, 1e5), 0.0])
    assert dl.make({"A": silent}, [LAST]) == {LAST: []}
    assert dl.make({"A": bars(c).iloc[:-1], "B": bars(c)}, [LAST])[LAST][0]["s"] == "B"


def test_the_future_changes_no_day():
    """The lists of a day are the same when later days are added."""
    c = np.exp(np.cumsum(np.random.default_rng(3).normal(0, 0.02, 300))) * 100
    whole, short = dl.one(bars(c)), dl.one(bars(c).iloc[:-2])
    assert short and all(whole[d] == short[d] for d in short if d in whole) and set(whole) & set(short)


def test_the_table_says_whether_it_held():
    """Above its level: yes; below: no; a low the other way; unknown price or a split between: blank; the newest day has nothing to compare."""
    row = lambda s, c, **l: {"s": s, "c": c, "m": 1.0, "l": l}          # noqa: E731
    day = [row("A", 100.0, high=95.0), row("B", 100.0, high=95.0), row("C", 100.0, high=95.0), row("D", 100.0, high=95.0), row("E", 50.0, low=55.0, busy=4.0)]
    shown = dl.table(day, "high", {"A": 110.0, "B": 90.0, "D": 50.0}, {"A": "Metals"}, newest=False)
    assert list(shown["stock"]) == ["A", "B", "C", "D"] and list(shown["did it hold?"]) == ["yes", "no", "", ""] and list(shown["sector"]) == ["Metals", "", "", ""]
    assert shown["since then %"].tolist()[:2] == pytest.approx([10.0, -10.0]) and shown["since then %"].isna().tolist() == [False, False, True, True]
    assert dl.table(day, "low", {"E": 52.0}, {}, newest=False)["did it hold?"].tolist() == ["yes"]
    fresh = dl.table(day, "busy", {"E": 52.0}, {}, newest=True)
    assert list(fresh.columns) == ["stock", "sector", "close that day", "change that day %", "times a usual day"] and dl.table(day, "cold", {}, {}, newest=True).empty


def test_no_average_and_every_list_can_come():
    """The page's table gives no mean of what came after: the rules are under test elsewhere. Every list has its words."""
    code = inspect.getsource(dl.table) + inspect.getsource(dl.read)
    assert ".mean(" not in code and ".median(" not in code
    assert all(title and about and side in (-1, 0, 1) for title, about, side in dl.LISTS.values()) and dl.LANE == "models"


class Conn:
    """The stored rows."""

    def __init__(self, rows):
        """Rows: day, members, universe."""
        self.rows = rows

    def execute(self, sql, params):
        """The page's one statement."""
        assert sql == dl.READ_SQL and params == (dl.LANE, dl.VERSION, 10)
        return self

    def fetchall(self):
        """All of them."""
        return self.rows


def test_a_day_without_names_reads_as_empty():
    """The table of lists does not take an empty list: one empty entry stands for it."""
    assert dl.read(Conn([(LAST, [{"s": "A"}], [498]), (dt.date(2026, 12, 28), [{}], [499])])) == [(LAST, [{"s": "A"}], 498), (dt.date(2026, 12, 28), [], 499)]
