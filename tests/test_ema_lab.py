"""PREREG36, on invented prices only."""
import json

import numpy as np
import pandas as pd
import pytest

import ema_lab as el
import picture_lab as pl
from test_picture_lab import walk

DATES = [d.date() for d in pd.bdate_range("2022-01-03", periods=130)]


def candle(o, h, l, c):
    """Arrays of candles."""
    return {n: np.array(x, dtype=float) for n, x in zip("OHLC", (o, h, l, c), strict=True)}


def path(*last):
    """A calm rise of 70 candles, then the given (open, high, low, close)."""
    base = 100 + 0.2 * np.arange(70)
    o, h, l, c = base, base + 0.25, base - 0.05, base + 0.2
    return candle(*(np.r_[x, [k[i] for k in last]] for i, x in enumerate((o, h, l, c))))


def test_each_entry_is_found_where_it_was_drawn():
    """A touch with and without a candle; not when red or without reaching the line; the cross and the turn."""
    line = pl.average(path()["C"], el.LENGTH)[-1]
    on = lambda k, name: bool(el.entries(k, None)[name][-1])          # noqa: E731
    plain = path((line + 0.3, line + 0.5, line - 0.1, line + 0.35))
    assert on(plain, "touch") and on(plain, "touch in a trend") and not on(plain, "cross")
    small = path((113.6, 113.75, line - 0.1, 113.7))
    assert on(small, "touch") and on(small, "touch and candle")          # a hammer
    assert not on(path((line + 0.5, line + 0.6, line - 0.1, line + 0.3)), "touch") and not on(path((113.8, 114.3, 113.5, 114.2)), "touch")
    falling = {n: -x for n, x in path().items()}
    falling["H"], falling["L"] = falling["L"], falling["H"]
    below = pl.average(falling["C"], el.LENGTH)[-1]
    add = lambda *k: candle(*(np.r_[falling[n], k[i]] for i, n in enumerate("OHLC")))          # noqa: E731
    up = add(falling["C"][-1], below + 1, falling["C"][-1] - 0.1, below + 0.8)
    assert on(up, "cross") and on(up, "turn") and not on(up, "touch")
    assert on(add(falling["C"][-1], falling["H"][-1] + 0.1, falling["C"][-1] - 0.1, falling["H"][-1] + 0.05), "turn")
    assert not el.entries(path((line + 0.3, line + 0.5, line - 0.1, line + 0.35)), np.full(71, 500.0))["touch in a trend"].any()          # under the day's average price


def test_a_break_counts_for_twelve_candles():
    """A close above the last known top, known two candles after itself."""
    h = np.r_[np.full(10, 10.0), 12.0, np.full(9, 10.0), 13.0, np.full(20, 11.0)]
    c = np.r_[np.full(20, 9.5), 12.5, np.full(20, 10.5)]
    found = np.flatnonzero(el._broke({"H": h, "C": c}))
    assert found.tolist() == list(range(21, 33))


def test_leaving_by_hand():
    """Stop before target, an opening beyond the stop, the target, the end, a stop too near; sold short is the mirror."""
    d = {k: np.full((5, pl.DAY), 100.0) for k in "OHLCV"}
    d["L"][0, 50], d["H"][0, 50] = 98.0, 105.0
    d["O"][1, 60] = d["L"][1, 60] = d["C"][1, 60] = 97.0
    d["H"][2, 70] = 102.5
    d["O"][3, pl.OUT] = 101.0
    n = np.arange(5)
    got = el.leave(d, n, np.full(5, 40), np.ones(5, dtype=int), np.r_[np.full(4, 99.0), 99.9], np.full(5, 102.0), np.full(5, pl.OUT))
    assert got[:4] == pytest.approx([-1.0, -3.0, 2.0, 1.0]) and np.isnan(got[4])
    m = {"O": 200 - d["O"], "H": 200 - d["L"], "L": 200 - d["H"], "C": 200 - d["C"], "V": d["V"]}
    assert el.leave(m, n, np.full(5, 40), -np.ones(5, dtype=int), np.r_[np.full(4, 101.0), 100.1], np.full(5, 98.0), np.full(5, pl.OUT))[:4] == pytest.approx(got[:4])


def test_a_trade_leaves_after_a_later_close_across_the_average():
    """Never because of the candle it was decided on; the end when no candle closes across."""
    c = np.full((1, pl.DAY), 100.0) + np.linspace(0, 5, pl.DAY)
    c[0, 100:105] = 90.0
    d = {"O": c, "H": c, "L": c, "C": c, "V": np.ones_like(c)}
    left = el._left(pl.candles(d, 5), 5, 9, 1)
    assert left[18] == 106 and left[19] == 106 and left[20] > 106 and left[-1] == pl.OUT


def daily(o, h, l):
    """Daily bars."""
    return {"O": np.array(o, dtype=float), "H": np.array(h, dtype=float), "L": np.array(l, dtype=float)}


def test_a_daily_trade_by_hand():
    """Stop within the day, an opening beyond it, target, the average, the last session, a stop too far."""
    flat = lambda **at: daily(*(np.r_[[at.get(f"{n}{i}", 100.0) for i in range(30)]] for n in "ohl"))          # noqa: E731
    none = np.zeros(30, dtype=bool)
    one = lambda d, across=none, side=1, stop=95.0, way="twice the risk": el.one_daily(d, across, 2, side, stop, way)          # noqa: E731
    assert one(flat(l4=94.0)) == (pytest.approx(-5.0), 4, False) and one(flat(o5=93.0, l5=93.0)) == (pytest.approx(-7.0), 5, True) and one(flat(h6=111.0)) == (pytest.approx(10.0), 6, False)
    across = none.copy()
    across[7] = True
    assert one(flat(o8=101.0), across, way="close across") == (pytest.approx(1.0), 8, True) and one(flat(h6=111.0, o22=103.0), across, way="end") == (pytest.approx(3.0), 22, True)
    assert one(flat(), stop=80.0) is None and one(flat(), stop=101.0) is None and one(flat(h4=106.0), side=-1, stop=105.0) == (pytest.approx(-5.0), 4, False)


def trades_of(days, dates):
    """All trades of one stock before the last quarter, in a form that can be compared."""
    inner, outer, _ = el.stock([(days, dates)], "X")
    return inner, outer


@pytest.mark.parametrize("cut", [80, 100])
def test_the_future_changes_no_trade_of_the_past(cut):
    """Sessions from the cut on are other ones: every trade that ended before is the same."""
    a, b, other = walk(3, 130), walk(3, 130), walk(99, 130)
    for k in "OHLCV":
        b[k][cut:] = other[k][cut:]
    (ia, oa), (ib, ob) = trades_of(a, DATES), trades_of(b, DATES)
    last = np.datetime64(DATES[cut])
    assert set(ia) == {(n, v) for n in (9, 5, 14) for v in el.VERSIONS if v[0] != el.DAILY}
    for key in ia:
        assert ia[key][ia[key]["day"] < last].equals(ib[key][ib[key]["day"] < last])
    assert sum(len(t[t["day"] < last]) for t in ia.values()) > 1000
    ended = lambda found: {k: [(r[2], r[3], r[4], r[5]) for r in rows if r[5] < cut and r[2] < cut - el.HOLD - 2] for k, rows in found.items()}          # noqa: E731
    assert ended(oa) == ended(ob) and sum(map(len, ended(oa).values())) > 10


@pytest.mark.parametrize("size", el.SIZES)
def test_within_a_session_nothing_later_is_used(size):
    """Every price from the minute of the decision on is another one: the same entry with the same side and stop is found."""
    a = walk(5, 60)
    lot = np.ones(60, dtype=int)
    before = el.within_day(a, size, 9, lot)["touch", "end"]
    k, a_day = pl.candles(a, size), -(-pl.DAY // size)
    for day in before["day"][-6:]:
        signals = [(n, s) for s in (1, -1) for n in np.flatnonzero(el.entries(pl.turned(k, s), s * el.fair_price(a, size))["touch"][day * a_day:(day + 1) * a_day])]
        for n, side in signals[:4]:
            b, end = {x: v.copy() for x, v in a.items()}, (n + 1) * size
            for x in "OHLC":
                b[x][day, end:] = b[x][day + 1:] = a["C"][day, end - 1]
            assert el.entries(pl.turned(pl.candles(b, size), side), side * el.fair_price(b, size))["touch"][day * a_day + n]


def test_bought_and_sold_are_mirrors():
    """Prices turned round a middle give the same signals on the other side."""
    a = walk(7, 60)
    b = {"O": 400 - a["O"], "H": 400 - a["L"], "L": 400 - a["H"], "C": 400 - a["C"], "V": a["V"]}
    for size in (5, 60, el.DAILY):
        ka, kb = pl.candles(a, size), pl.candles(b, size)
        up, down = el.entries(ka, None), el.entries(pl.turned(kb, -1), None)
        assert all((up[e] == down[e]).all() for e in el.ENTRIES) and sum(x.sum() for x in up.values()) > 0


def test_the_average_stock_is_taken_off():
    """Two stocks, one doubles between two stretches: that step is no move; a sale has the average added."""
    when = pd.to_datetime(["2024-01-01", "2024-01-02", "2024-01-03"])
    prices = {"A": pd.DataFrame({"open": [100.0, 102.0, 204.0], "close": [101.0, 102.0, 204.0], "part": [0, 0, 1]}, index=when), "B": pd.DataFrame({"open": [100.0, 100.0, 104.0], "close": [100.0, 100.0, 104.0], "part": [0, 0, 0]}, index=when)}
    m = el.Market(prices)
    assert m.moved(when[0], when[1], True) == pytest.approx(1.0) and m.moved(when[0], when[2], True) == pytest.approx((1.01 * 1.04 - 1) * 100) and m.moved(when[0], when[0], False) == pytest.approx(0.5)
    t = el.against([("A", when, 0, -1, 3.0, 1, True, None, (1, (2.0, 1, True)))], m)
    assert t.loc[0, "made"] == pytest.approx(4.0) and np.isnan(t.loc[0, "later"]) and t.loc[0, "lot"] == pytest.approx(1.0)


def test_a_missing_session_is_no_move_of_the_average():
    """A has no Tuesday: its move from Monday to Wednesday belongs to no single day."""
    when = pd.to_datetime(["2024-01-01", "2024-01-02", "2024-01-03"])
    one = lambda days, opened: pd.DataFrame({"open": opened, "close": opened, "part": 0}, index=days)          # noqa: E731
    m = el.Market({"A": one(when[[0, 2]], [100.0, 110.0]), "B": one(when, [100.0, 100.0, 100.0])})
    assert m.moved(when[0], when[1], True) == 0 and m.moved(when[0], when[2], True) == 0


def test_the_later_and_the_drawn_trade_leave_by_their_own_candles():
    """Entered one candle later, the candle before it cannot end the trade; drawn on the other side, that side's candles end it."""
    a, lot = walk(11, 60), np.tile([1, -1], 30)
    t, size = el.within_day(a, 5, 9, lot)["touch", "close across"], 5
    k = pl.candles(a, size)
    assert np.isfinite(t["later"]).mean() > 0.8 and len(t["day"]) > 40
    same = lot[t["day"]] == t["side"]
    assert same.any() and np.allclose(t["lot"][same], t["made"][same]) and not np.allclose(np.nan_to_num(t["lot"][~same]), np.nan_to_num(t["made"][~same])) and len(k["C"]) == 60 * 75


def test_a_held_trade_sees_the_first_minute_of_the_next_days():
    """A dip at 9:15 of a later day that is gone a minute later still meets the stop."""
    a = walk(3, 130)
    n, side, *_ = next(r for r in el.over_days(a, 9, np.ones(130, dtype=int))["touch", "end"] if r[1] > 0 and r[3] > r[0] + 1)
    b = {x: v.copy() for x, v in a.items()}
    b["L"][n + 1, 0] = 1.0
    row = next(r for r in el.over_days(b, 9, np.ones(130, dtype=int))["touch", "end"] if r[0] == n)
    assert row[3] == n + 1 and row[2] < 0


def invented(means, later=None, stocks=20):
    """Trades of three versions in every month for the three averages."""
    rng, out = np.random.default_rng(4), {}
    for version, mean in means.items():
        for length in (9, 5, 14):
            rows = [{"stock": k % stocks, "day": pd.Timestamp(m.year, m.month, 5), "side": 1 if k % 2 else -1, "made": rng.normal(mean, 0.4), "later": rng.normal(mean if later is None else later, 0.4), "lot": rng.normal(0, 0.4)} for m in (el.DAILY_MONTHS if version[0] == el.DAILY else el.MONTHS) for k in range(25)]
            out[length, version] = pd.DataFrame(rows)
    return out


def test_a_good_version_is_a_candidate_and_chance_is_not(monkeypatch):
    """One good, one worth nothing, one with too few; good only at the first candle; good only with the 9."""
    monkeypatch.setattr(el, "DRAWS", 20_000)
    monkeypatch.setattr(el, "LEVEL", 0.001)
    good, plain, day = el.VERSIONS[0], el.VERSIONS[4], el.VERSIONS[-1]
    found = el.look(invented({good: 1.0, plain: 0.2, day: 1.2}))
    assert len(found) == 90 and found[el.name_of(good)]["status"] == found[el.name_of(day)]["status"] == "CANDIDATE" and found[el.name_of(plain)]["status"] == "NOT SHOWN" and json.dumps(found)
    assert found[el.name_of(day)]["month_after_cost"] == pytest.approx(0.8, abs=0.1) and sum(x["status"] == "TOO FEW" for x in found.values()) == 87
    thin = invented({day: 1.2})
    thin = {key: t[t["day"] != pd.Timestamp(2023, 5, 5)] for key, t in thin.items()}
    seen = el.look(thin)[el.name_of(day)]
    assert seen["status"] == "TOO FEW" and seen["fewest_a_month"] == 0 and seen["trades"] == 32 * 25 and seen["before_cost"] > 1 and "chance_of_luck" not in seen          # described all the same
    assert el.look(invented({good: 1.0}, later=0.1))[el.name_of(good)]["status"] == "NOT SHOWN"
    alone = invented({good: 1.0})
    alone[5, good]["made"] -= 1.0
    assert el.look(alone)[el.name_of(good)]["status"] == "NOT SHOWN"
    del alone[5, good]
    assert el.look(alone)[el.name_of(good)]["status"] == "NOT SHOWN" and all(x["status"] == "TOO FEW" for x in el.look({}).values())


def test_all_stocks_are_added_up_and_unread_months_counted():
    """Two stocks from invented minutes, one of them never readable."""
    a = walk(2, 70)
    dates = [d.date() for d in pd.bdate_range("2024-01-01", periods=70)]
    index = pd.DatetimeIndex([pd.Timestamp(d) + pd.Timedelta(minutes=555 + m) for d in dates for m in range(pl.DAY)])
    bars = pd.DataFrame({n: a[s].ravel() for n, s in zip(("Open", "High", "Low", "Close", "Volume"), "OHLCV", strict=True)}, index=index)
    read = lambda key, first, last: None if key == "bad" else bars[(index.date >= first) & (index.date <= last)]          # noqa: E731
    trades, count = el.gather({"A": "good", "B": "bad"}, read, dates[0], dates[-1])
    assert count == {"stocks": 1, "sessions": 70, "left_out": 0, "months": 8, "unread": 4} and trades[9, (5, "touch", "end")]["stock"].unique().tolist() == [1]
    assert set(v for _, v in trades) == set(el.VERSIONS)


def test_the_rules_say_what_the_program_does():
    """Ninety versions, the level with enough draws to reach it, and no key without which anything is read."""
    from pathlib import Path
    text = (Path(el.__file__).parent / "PREREG36_NINE_EMA_2026-12-30.md").read_text(encoding="utf-8")
    assert len(el.VERSIONS) == len(set(el.VERSIONS)) == 90 and "90 ways" in text and "3,000,000 draws" in text and 1 / (el.DRAWS + 1) < el.LEVEL


def test_without_keys_nothing_is_read(monkeypatch):
    """It stops at once."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert el.main(["--study"]) == 2
