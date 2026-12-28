"""PREREG29, on invented prices only."""
import datetime as dt
import json

import numpy as np
import pandas as pd
import pytest

import picture_lab as pl

DATES = [d.date() for d in pd.bdate_range("2022-01-03", periods=60)]


def walk(seed: int = 1, n: int = 60) -> pl.Days:
    """Invented sessions: a random walk by the minute."""
    rng = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(rng.normal(0, 0.0009, n * pl.DAY)))
    o = np.r_[100.0, c[:-1]]
    h, l = np.maximum(o, c) * (1 + rng.exponential(0.0002, len(c))), np.minimum(o, c) * (1 - rng.exponential(0.0002, len(c)))
    return {k: x.reshape(n, pl.DAY) for k, x in zip("OHLCV", (o, h, l, c, rng.integers(100, 1000, len(c)).astype(float)), strict=True)}


def test_candles_begin_anew_each_session():
    """Four hours, one hour and five minutes of the same prices."""
    d = walk()
    k = pl.candles(d, 240)
    assert len(k["C"]) == 120 and k["O"][2] == d["O"][1, 0] and k["C"][1] == d["C"][0, -1] and k["H"][1] == d["H"][0, 240:].max()
    assert len(pl.candles(d, 60)["C"]) == 420 and pl.candles(d, 5)["V"].sum() == pytest.approx(d["V"].sum())


def test_the_picture_of_the_sweep_is_found_where_it_was_drawn():
    """Two equal lows, a dip under both that closes above, the averages cross, the last top is broken, a pull back to the average."""
    def line(*points):
        """Straight lines from point to point."""
        return np.concatenate([np.linspace(a, b, n, endpoint=False) for (a, b, n) in points])
    c = line((110, 104, 45), (104, 100, 8), (100, 103, 8), (103, 100.05, 8), (100.05, 102, 5), (102, 100.2, 5), (100.2, 105, 12), (105, 103.6, 5), (103.6, 112, 20))
    h, l = c + 0.1, c - 0.1
    s = 79
    l[s], c[s] = 99.0, 100.4
    found = pl.sweep_and_cross({"O": c, "H": h, "L": l, "C": c, "V": np.ones(len(c))})
    assert len(found) == 1 and s < found[0][0] < s + pl.WAIT + pl.RETEST and l[s] < found[0][1] < c[found[0][0]] and found[0][2] == 4.0


@pytest.mark.parametrize("cut", [40, 48, 56])
def test_the_future_changes_no_trade_of_the_past(cut):
    """Sessions after the cut are other ones: what was decided until then stays the same."""
    a, b = walk(3), walk(3)
    other = walk(99)
    for k in "OHLC":
        b[k][cut:] = other[k][cut:]
    seen_a, seen_b = pl.cases(a), pl.cases(b)
    assert all(any(x[0] < cut for x in seen_a[r]) for r in pl.RULES)
    assert all([x for x in seen_a[r] if x[0] < cut] == [x for x in seen_b[r] if x[0] < cut] for r in pl.RULES)
    assert sum(len(v) for v in seen_a.values()) > 5


def test_within_a_session_nothing_later_is_used():
    """Every price from the minute of the decision on is another one."""
    a = walk(5)
    for r in pl.RULES:
        for case in pl.cases(a)[r][:6]:
            b = {k: v.copy() for k, v in a.items()}
            day, minute = case[0], case[1] - 1
            for k in "OHLC":
                b[k][day, minute:] = a["C"][day, minute - 1]
                b[k][day + 1:] = a["C"][day, minute - 1]
            assert case in pl.cases(b)[r]


def test_a_low_must_be_lower_on_both_sides():
    """Of two equal neighbours neither is a turning point."""
    assert pl.lows(np.array([3, 2, 1, 1, 2, 3.0])).tolist() == [] and pl.lows(np.array([3, 2, 1, 2, 3.0])).tolist() == [2]


@pytest.mark.parametrize("seed", range(4))
def test_cutting_the_candles_anywhere_takes_no_signal_away(seed):
    """The signals of a series are those of every shorter one up to its end: overlapping dips do not wait for each other."""
    five = pl.candles(walk(seed, 14), 5)
    whole = pl.sweep_and_cross(five)
    for end in range(300, len(five["C"]), 37):
        assert pl.sweep_and_cross({k: x[:end] for k, x in five.items()}) == [s for s in whole if s[0] < end]


def test_a_break_on_little_volume_ends_the_zone():
    """The same hours, once with a heavy and once with a light last break."""
    k = pl.candles(walk(3), 60)
    heavy = next(n for n, bottom, _ in pl.zones(k) if bottom == bottom)
    k["V"][heavy] = 0.0
    assert [x for x in pl.zones(k) if x[0] == heavy][0][1] != [x for x in pl.zones(k) if x[0] == heavy][0][1]


def test_one_trade_a_day_and_a_zone_and_what_is_not_traded_uses_nothing_up():
    """Three signals of one zone: the first cannot be entered (its stop is too near), the second is traded, the third comes too late; another zone on the same day too."""
    d = {k: np.vstack([x] * 3) for k, x in flat().items()}
    case = lambda day, minute, stop, zone: (day, minute, 15, 1, stop, 104.0, zone)
    found = [case(0, 31, 99.95, 7), case(0, 61, 99.0, 7), case(0, 91, 99.0, 8), case(1, 31, 99.0, 7), case(2, 31, 99.0, 8)]
    assert [c for c, _ in pl.chosen(d, pl.RULES[1], found)] == [found[1], found[4]]
    assert pl.aim(d, pl.RULES[0], (0, 61, 5, -1, 101.0, 4.0, None)) == 96.0


def test_a_sale_is_a_purchase_upside_down():
    """The zones of turned prices are the turned zones."""
    d = walk(7)
    around = 2 * 100.0
    m = {"O": around - d["O"], "H": around - d["L"], "L": around - d["H"], "C": around - d["C"], "V": d["V"]}
    plain, mirror = pl.zones(pl.turned(pl.candles(d, 60), -1)), pl.zones(pl.candles(m, 60))
    assert [x[0] for x in plain] == [x[0] for x in mirror]
    assert np.allclose([x[1] + around for x in plain], [x[1] for x in mirror], equal_nan=True)


def flat(price: float = 100.0) -> pl.Days:
    """One session that does not move."""
    return {k: np.full((1, pl.DAY), price) for k in "OHLC"} | {"V": np.ones((1, pl.DAY))}


def test_stop_before_target_and_out_at_ten_past_three():
    """One session, one trade, each way out."""
    d = flat()
    assert pl.follow(d, 0, 50, 1, 99.0, 104.0) == 0.0
    d["H"][0, 80], d["L"][0, 80] = 105.0, 98.0
    assert pl.follow(d, 0, 50, 1, 99.0, 104.0) == pytest.approx(-1.0) and pl.follow(d, 0, 50, -1, 101.0, 96.0) == pytest.approx(-1.0)
    d = flat()
    d["O"][0, 90] = d["L"][0, 90] = 97.0
    assert pl.follow(d, 0, 50, 1, 99.0, 104.0) == pytest.approx(-3.0)
    d = flat()
    d["H"][0, pl.OUT] = 110.0
    assert pl.follow(d, 0, 50, 1, 99.0, 104.0) == 0.0
    d["H"][0, 100] = 110.0
    assert pl.follow(d, 0, 50, 1, 99.0, 104.0) == pytest.approx(4.0)
    assert pl.follow(d, 0, 50, 1, 99.9, 104.0) is None and pl.follow(d, 0, 50, 1, 95.0, 104.0) is None and pl.follow(d, 0, 50, 1, 101.0, 104.0) is None


def trades(edge: float, each: int = 30) -> list[dict]:
    """Invented trades over all months."""
    rng = np.random.default_rng(4)
    return [{"when": m.start_time.date(), "side": 1 if i % 2 else -1, "made": edge + rng.normal(0, 1), "later": None if i % 9 == 0 else edge, "lot": 0.0} for m in pd.period_range(pl.FIRST, pl.LAST, freq="M") for i in range(each)]


def test_the_look_tells_worth_from_luck_and_too_few(monkeypatch):
    """A strong rule, one eaten by cost, and two with too few trades."""
    monkeypatch.setattr(pl, "DRAWS", 20_000)
    seen = pl.look({pl.RULES[0]: trades(1.0), pl.RULES[1]: trades(0.2)})
    assert seen[pl.RULES[0]]["status"] == "CANDIDATE" and seen[pl.RULES[1]]["status"] == "NOT SHOWN" and seen[pl.RULES[1]]["described"]["one_candle_later"] == pytest.approx(0.2)
    seen = pl.look({pl.RULES[0]: trades(1.0, 5), pl.RULES[1]: []})
    assert {x["status"] for x in seen.values()} == {"TOO FEW"}


def minutes(days: pl.Days, dates) -> pd.DataFrame:
    """The bars as the provider sends them."""
    index = pd.DatetimeIndex([pd.Timestamp(d) + pd.Timedelta(minutes=555 + m) for d in dates for m in range(pl.DAY)])
    return pd.DataFrame({n: days[k].ravel() for k, n in zip("OHLCV", ("Open", "High", "Low", "Close", "Volume"), strict=True)}, index=index)


def test_all_together_with_a_split_an_unread_month_and_the_hours():
    """Two stocks from the bars to the table."""
    d = walk(8)
    for k in "OHLC":
        d[k][30:] /= 5.0
    bars = minutes(d, DATES)
    read = lambda key, a, b: None if a.month == 3 and key == "B" else bars[(bars.index >= pd.Timestamp(a)) & (bars.index < pd.Timestamp(b) + pd.Timedelta(days=1))]
    found, clock, count = pl.gather({"ONE": "A", "TWO": "B"}, read, dt.date(2022, 1, 3), dt.date(2022, 3, 31))
    assert count["stocks"] == 2 and count["unread"] == 1 and count["months"] == 6 and len(pl.sessions(bars)[0]) == 2
    table = pl.clock_table(clock)
    assert list(table) == list(pl.WINDOWS) and sum(x["volume_share_pct"] for x in table.values()) == pytest.approx(100, abs=0.01)
    assert all(abs(x["went_on_share_pct"] - 50) < 25 for w, x in table.items() if w != "09:15-09:45") and json.dumps(table)          # these nights have no gap
    first = pl.hours(walk(8), np.r_[np.nan, np.full(59, 90.0)])
    assert first[first["window"] == "09:15-09:45"]["went_on"].isna().sum() == 1
    assert all({"when", "side", "made", "later", "lot"} == set(t) for v in found.values() for t in v)


def test_without_keys_nothing_is_read(monkeypatch):
    """Without the keys the program stops."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert pl.main(["--check"]) == 2
