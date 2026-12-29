"""PREREG35, on invented prices only."""
import json

import numpy as np
import pandas as pd
import pytest

import classics_lab as cl
import indicator_lab as il
import scans_lab as sl
import technical_indicators as ti
import test_lab as tl
from test_classics_lab import DAYS, bars


@pytest.fixture(scope="module")
def market() -> cl.Market:
    """One market for the tests that do not change it."""
    return cl.Market(bars())


def stock(c, o=None, h=None, l=None, v=None, days=DAYS):
    """One stock's bars from closes; the high and low stand 0.1 beside the body."""
    c = np.asarray(c, dtype=float)
    o = np.r_[c[0], c[:-1]] if o is None else np.asarray(o, dtype=float)
    week = pd.factorize(days[:len(c)].to_period("W"))[0]
    return {"o": pd.Series(o), "c": pd.Series(c), "h": pd.Series(np.maximum(o, c) + 0.1 if h is None else h), "l": pd.Series(np.minimum(o, c) - 0.1 if l is None else l),
            "v": pd.Series(np.full(len(c), 1000.0) if v is None else v), "week": pd.Series(week), "ends": pd.Series(np.r_[week[1:] != week[:-1], False])}


def on(found):
    """The evenings named."""
    return np.flatnonzero(found).tolist()


def test_the_level_can_be_reached():
    """With no draw as good as the scan, the chance of luck is below the level; with 400,000 draws it would not be."""
    assert 1 / (sl.DRAWS + 1) < sl.LEVEL < 1 / 400_001
    assert sl.LEVEL == pytest.approx(0.0000015259, rel=1e-3) and tl.DRAWS != sl.DRAWS


def test_the_rsi_scans():
    """A fall under the average warns once; a dip in a long rise is oversold; a rise is very strong."""
    fall = stock(np.r_[np.linspace(100, 130, 100) + np.tile([0, 1], 50), np.linspace(130, 80, 40)])
    named = on(sl.weak_rsi(fall, 14, 50))
    line = ti.rsi(fall["c"], 14)
    assert named and all(line[d] < 40 <= line[d - 1] and d >= 100 for d in named)
    dip = stock(np.r_[np.linspace(100, 300, 250) + np.tile([0, 3], 125), np.linspace(300, 270, 12)])
    named = on(sl.oversold(dip, 14, 200))
    assert named and min(named) > 250 and all(ti.rsi(dip["c"], 14)[d] < 35 for d in named)
    assert on(sl.very_strong(stock(np.linspace(100, 200, 60)), 14))[-1] == 59
    assert not sl.very_strong(stock(100 + np.tile([0, 1], 40)), 14).any()


def test_the_weekly_rsi_knows_only_the_week_so_far():
    """On a week's last day it is the RSI of the weekly closes; a later day of the week does not change an earlier one."""
    c = 100 * np.exp(np.cumsum(np.random.default_rng(5).normal(0, 0.02, 300)))
    b = stock(c)
    week, line = b["week"].to_numpy(), sl.weekly_rsi(b["c"], b["week"].to_numpy(), 14)
    last = np.flatnonzero(np.r_[week[1:] != week[:-1], True])
    want = ti.rsi(pd.Series(c[last]), 14).to_numpy()
    known = np.isfinite(want) & np.isfinite(line.to_numpy()[last])
    assert known.sum() > 40 and np.allclose(line.to_numpy()[last][known], want[known])
    later = c.copy()
    later[202:] *= 1.3
    assert np.allclose(sl.weekly_rsi(pd.Series(later), week, 14)[:202], line[:202], equal_nan=True) and week[202] == week[201]
    both = sl.week_and_day(b, 14)
    day = ti.rsi(b["c"], 14)
    assert on(both) and all(line[d] > 60 and day[d] > 60 >= day[d - 1] for d in on(both))


def test_the_averages_must_all_be_in_order():
    """A steady rise is in order once the longest average is known; a fall never is."""
    assert on(sl.in_order(stock(np.linspace(100, 300, 260)), 200)) == list(range(199, 260))
    assert not sl.in_order(stock(np.linspace(300, 100, 260)), 200).any()
    turned = sl.in_order(stock(np.r_[np.linspace(300, 100, 250), np.linspace(100, 130, 30)]), 200)
    assert not turned.any()


def test_a_new_high_leaves_today_out():
    """The close must pass the highs before today; today's own high is no hurdle, and a high of today alone is not enough."""
    c = np.r_[np.full(30, 100.0), 101.0, 100.0, 100.0]
    b = stock(c)
    b["h"][30], b["h"][32] = 105.0, 110.0
    assert on(sl.year_high(b, 20)) == [30]


def test_the_weeks_high_needs_its_last_day_and_volume():
    """Only on the last evening of the week, and only with one and a half times the usual volume."""
    n = 5 * 26
    c, v = np.full(n, 100.0), np.full(n, 1000.0)
    c[5 * 24 + 2:5 * 25] = 104.0
    quiet = stock(c, v=v)
    v2 = v.copy()
    v2[5 * 24:5 * 25] = 1600.0
    assert not sl.week_high(quiet, 20).any() and on(sl.week_high(stock(c, v=v2), 20)) == [5 * 25 - 1]


def test_a_gap_must_hold():
    """More than 2% up at the open and a close above it."""
    c = np.array([100.0, 104.0, 104.0, 106.0, 108.0])
    assert on(sl.gap_held(stock(c, o=[100, 103, 104, 107, 107]))) == [1]


def test_a_narrow_range_is_a_close_in_the_middle():
    """The narrowest of the window; and the trend decides which way."""
    n = 80
    c = np.linspace(100, 180, n)
    b = stock(c, h=c + 2.0, l=c - 1.0)
    b["h"][70], b["l"][70] = c[70] + 1.5, c[70] - 1.5
    assert sl.narrow(b, 10)[70]
    assert sl.narrow_rising(b, 10, 50)[70] and not sl.narrow_falling(b, 10, 50)[70]
    down = stock(c[::-1], h=c[::-1] + 2.0, l=c[::-1] - 1.0)
    down["h"][70], down["l"][70] = c[::-1][70] + 1.5, c[::-1][70] - 1.5
    assert sl.narrow_falling(down, 10, 50)[70] and not sl.narrow_rising(down, 10, 50)[70]


def test_the_future_changes_no_evening():
    """Other prices from session 500 on: every evening before names the same stocks."""
    b, other = bars(), bars(seed=9)
    for n, x in enumerate(b.values()):          # some mornings that open 3% up and go on
        for d in range(210 + n % 7, 690, 40):
            x.iloc[d, 0] = x["Close"].iloc[d - 1] * 1.03
            x.iloc[d, 3] = x.iloc[d, 0] * 1.01
            x.iloc[d, 1], x.iloc[d, 2] = x.iloc[d, 3] * 1.004, x.iloc[d, 0] * 0.996
    mixed = {}
    for s, x in b.items():
        later = other[s].iloc[500:].copy()
        later[["Open", "High", "Low", "Close"]] *= x["Close"].iloc[499] / other[s]["Close"].iloc[499]
        mixed[s] = pd.concat([x.iloc[:500], later])
    a, z = cl.Market(b), cl.Market(mixed)
    for name, (scan, _, chosen) in {**sl.KEPT, **sl.NEXT_DAY}.items():
        first, second = sl.named(a, scan, chosen), sl.named(z, scan, chosen)
        assert first.any() and not first[:il.WARM].any() and (first[:499] == second[:499]).all(), name
        assert not (first & ~a.all).any()
    for name, (scan, _, chosen) in sl.KEPT.items():
        assert (sl.held(a, scan, chosen)[:498] == sl.held(z, scan, chosen)[:498]).all(), name


def test_the_day_trade_is_counted_by_hand(market, monkeypatch):
    """Named on one evening: in at the next open, out at that close, against the average of the 500, a twentieth of the money; the other side is the mirror."""
    monkeypatch.setattr(cl, "JUDGED", ("2022-01", "2024-08"))
    pick = np.zeros(market.c.shape, dtype=bool)
    d, s = next((d, s) for s in range(70) for d in range(400, 420) if market.moves.open[d + 1, s] and market.all[d, s])
    pick[d, s] = True
    own = market.c[d + 1] / market.o[d + 1] - 1
    up, down = sl.next_day(market, pick, 1), sl.next_day(market, pick, -1)
    assert up["described"]["trades"] == 1 and up["described"]["beat_average_pct"] + down["described"]["beat_average_pct"] == 100 and up["described"]["a_trade_against_average_before_cost"] == pytest.approx(100 * (own[s] - own[market.all[d]].mean()), abs=1e-3) and up["made"].sum() == pytest.approx(100 * (own[s] - own[market.all[d]].mean()) / 20) and up["cost"].sum() == pytest.approx(100 * tl.SAME_DAY_COST / 20)
    assert down["made"].sum() == pytest.approx(-up["made"].sum()) and down["cost"].sum() == pytest.approx(up["cost"].sum())
    assert abs(sl.next_day(market, market.all, 1)["made"]).max() < 0.35          # all of them: the average, but for those that opened too far away


def test_wider_finds_a_planted_move(monkeypatch):
    """After each narrow day the next range is doubled in the prices: found; in untouched prices next to nothing; without the best stock it still holds."""
    monkeypatch.setattr(cl, "JUDGED", ("2023-01", "2024-07"))
    b = bars()
    plain = cl.Market(b)
    pick = sl.named(plain, sl.narrow, {"window": 10})
    wide = {}
    for n, (name, x) in enumerate(sorted(b.items())):
        x, rows = x.copy(), np.flatnonzero(pick[:-1, n]) + 1
        x.iloc[rows, 1] *= 1.02
        x.iloc[rows, 2] *= 0.98
        wide[name] = x
    line, best, days = sl.wider(cl.Market(wide), 10, 20)
    none = sl.wider(plain, 10, 20)[0]
    assert line.mean() > 5 * abs(none.mean()) and line.min() > 0 and days > 500 and 0 <= best < 70
    assert sl.wider(cl.Market(wide), 10, 20, without=best)[0].mean() > 0


def test_the_best_stock_is_weighed_as_the_months_are(market, monkeypatch):
    """One stock is a little ahead on every day of one month, another far ahead on the only day of the next: by the months' means the second gave more."""
    monkeypatch.setattr(cl, "JUDGED", ("2024-02", "2024-03"))
    month, pick, h = market.index.to_period("M"), np.zeros(market.c.shape, dtype=bool), market.h.copy()
    first, second = np.flatnonzero(month == pd.Period("2024-02")), np.flatnonzero(month == pd.Period("2024-03"))
    pick[first - 1, 3], pick[second[4] - 1, 7] = True, True
    h[first, 3] *= 1.02
    h[second[4], 7] *= 1.12
    pick &= market.all
    changed = cl.Market(bars())
    changed.h = h
    monkeypatch.setattr(sl, "named", lambda *a: pick.copy())
    line, best, days = sl.wider(changed, 10, 20)
    assert len(line) == 2 and best == 7 and days == len(first) + 1


def test_the_look_and_the_check(market, monkeypatch, tmp_path, capsys):
    """On prices of chance nothing passes; the commands refuse a key and look only when the data is whole."""
    monkeypatch.setattr(cl, "JUDGED", ("2023-01", "2024-07"))
    monkeypatch.setattr(cl, "HALF", "2023-10")
    monkeypatch.setattr(sl, "DRAWS", 300)
    found = sl.study(market)["judged"]
    assert set(found) == {*sl.KEPT, *sl.NEXT_DAY, sl.MOVES_MORE} and {v["status"] for v in found.values()} == {"NOT SHOWN"}
    for name, (_, _, chosen) in {**sl.KEPT, **sl.NEXT_DAY}.items():
        v = found[name]
        assert len(v["critic"]) == 4 + 2 * len(chosen) and v["a_month"] == pytest.approx(v["described"]["before_cost"] - v["described"]["cost"], abs=2e-4)
    target = tmp_path / "bars.parquet"
    pd.concat(bars(), names=["stock", "day"]).to_parquet(target)
    for name in ("DATABASE_URL", "UPSTOX_ANALYTICS_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    capsys.readouterr()
    assert sl.main(["--check", "--bars", str(target)]) == 0
    seen = json.loads(capsys.readouterr().out)
    assert seen["ready"] is False and set(seen["trades"]) == set(found) and "judged" not in seen and seen["months_moves_more"] == 19
    assert sl.main(["--study", "--bars", str(target)]) == 1 and capsys.readouterr().out == ""
    monkeypatch.setenv("DATABASE_URL", "postgres://secret")
    assert sl.main(["--check", "--bars", str(target)]) == 1


def test_a_planted_scan_is_found_and_a_warning_counts_the_other_way(market, monkeypatch):
    """Stocks that fall after they are named: bought it loses, as a warning it gains."""
    monkeypatch.setattr(cl, "JUDGED", ("2023-01", "2024-07"))
    step, average = il.returns(market)
    hold = sl.held(market, sl.very_strong, {"length": 14, "sessions": 20})
    worse = np.where(hold, step - 0.01, step)
    made = il.money(market, hold, worse, average)["made"]
    assert made.mean() < 0 and (-made).mean() > 0
