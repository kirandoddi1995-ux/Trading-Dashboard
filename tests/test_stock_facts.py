"""The daily figures of one stock on invented prices."""
import datetime as dt

import numpy as np
import pandas as pd
import pytest

import stock_facts as sf
import technical_indicators as ti

DAYS = pd.bdate_range(end="2026-12-29", periods=300)
LAST = DAYS[-1].date()


def bars(close):
    """Daily bars from closes; high and low stand 1 beside the body."""
    c = np.asarray(close, dtype=float)
    o = np.r_[c[0], c[:-1]]
    return pd.DataFrame({"Open": o, "High": np.maximum(o, c) + 1, "Low": np.minimum(o, c) - 1, "Close": c, "Volume": 1e5}, index=DAYS[-len(c):])


def walk(n=300, seed=1):
    """A random price."""
    return 100 * np.exp(np.cumsum(np.random.default_rng(seed).normal(0, 0.01, n)))


def test_the_figures_by_hand():
    """Averages, the year's ends, the last closes, and the RSI the charts show."""
    c = walk()
    b, found = bars(c), sf.one(bars(c))
    assert found["a50"] == pytest.approx(c[-50:].mean(), abs=0.01) and found["a200"] == pytest.approx(c[-200:].mean(), abs=0.01)
    assert found["y"] == [round(b["Low"][-252:].min(), 2), round(b["High"][-252:].max(), 2)] and found["x"] == [round(v, 2) for v in c[-14:]]
    assert (found["o"], found["h"], found["l"], found["c"]) == tuple(round(float(b[n].iloc[-1]), 2) for n in ("Open", "High", "Low", "Close"))
    assert sf.rsi(found) == pytest.approx(float(ti.rsi(b["Close"], 14).iloc[-1]), abs=0.1)
    assert sf.rsi(sf.one(b.iloc[:-1]), c[-1]) == pytest.approx(sf.rsi(found), abs=0.1)


def test_a_split_bends_nothing():
    """Half the price 60 days ago, not put right: the 50-day average stands, the 200-day one and the year are left out; 5 days ago: a short line, no average, no RSI."""
    c = walk()
    far, near = c.copy(), c.copy()
    far[-60:] /= 2
    near[-5:] /= 2
    found = sf.one(bars(far))
    assert found["a50"] == pytest.approx(far[-50:].mean(), abs=0.01) and found["a200"] is None and found["y"] is None and found["g"] == sf.one(bars(far[-60:]))["g"]
    found = sf.one(bars(near))
    assert len(found["x"]) == 5 and found["a50"] is None and sf.rsi(found) is None and found["c"] == round(near[-1], 2)


def test_young_silent_and_later_days():
    """100 days: no long average. No trade on the day: left out. A day after the asked one is not looked at."""
    young = sf.one(bars(walk(100)))
    assert young["a50"] and young["a200"] is None and young["y"] is None and sf.one(bars(walk(3)))["g"] is None
    silent = bars(walk())
    silent.iloc[-1, silent.columns.get_loc("Volume")] = 0
    assert [m["s"] for m in sf.make({"B": bars(walk()), "A": silent}, LAST)] == ["B"]
    day = DAYS[-2].date()
    assert sf.make({"A": bars(walk())}, day) == [{"s": "A", **sf.one(bars(walk()).iloc[:-1])}]


def test_reading_and_fitting():
    """The newest row by stock; nothing stored; a price of another basis does not fit."""
    class Conn:
        """One row or none."""

        def __init__(self, row):
            """The row."""
            self.row = row

        def execute(self, sql, params):
            """The one statement."""
            assert (sql, params) == (sf.READ_SQL, ("models", "stock-facts-v1", dt.date(2026, 12, 30)))
            return self

        def fetchone(self):
            """It."""
            return self.row
    assert sf.read(Conn((dt.date(2026, 12, 29), [{"s": "A", "c": 100.0}])), dt.date(2026, 12, 30)) == (dt.date(2026, 12, 29), {"A": {"s": "A", "c": 100.0}}) and sf.read(Conn(None), dt.date(2026, 12, 30)) == (None, {})
    assert sf.fits({"c": 100.0}, 101.0) and not sf.fits({"c": 100.0}, 50.0)
