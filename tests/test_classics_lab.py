"""PREREG31, on invented prices only."""
import json

import numpy as np
import pandas as pd
import pytest

import classics_lab as cl

DAYS = pd.bdate_range("2022-01-03", periods=690)


def bars(seed: int = 1, stocks: int = 70, days: pd.DatetimeIndex = DAYS) -> dict[str, pd.DataFrame]:
    """Invented daily bars that do not depend on each other."""
    rng, out = np.random.default_rng(seed), {}
    for s in range(stocks):
        close = 100 * np.exp(np.cumsum(rng.normal(0, 0.015, len(days))))
        opened = np.r_[100, close[:-1]] * (1 + rng.normal(0, 0.004, len(days)))
        out[f"S{s:03}"] = pd.DataFrame({"Open": opened, "High": np.maximum(opened, close) * 1.004, "Low": np.minimum(opened, close) * 0.996, "Close": close, "Volume": 1e5 * rng.integers(1000, 9000, len(days))}, index=days)
    return out


@pytest.fixture(scope="module")
def market() -> cl.Market:
    """One market for the tests that do not change it."""
    return cl.Market(bars())


def flat(n: int = 60) -> list[np.ndarray]:
    """Open, high, low, close of a stock that swings by 1 around 100."""
    return [np.full(n, 100.0), np.full(n, 100.5), np.full(n, 99.5), np.full(n, 100.0)]


def one(o, h, l, c, entry=20, leave=10, skips=False, late=0, average=None):
    """The rules on one stock that is always large."""
    n = len(c)
    zero = np.zeros(n) if average is None else average
    return cl.turtle_stock(o, h, l, c, np.ones(n, dtype=bool), zero, zero, entry, leave, skips, late)


def test_a_break_is_bought_at_its_price_and_left_two_n_below():
    """N is 1. The break of 100.5 is bought at 100.5; the next day falls through 99.5, the lowest of ten days, before it reaches the stop at 98.5."""
    o, h, l, c = flat()
    h[40], c[40] = 100.9, 100.8
    o[41], h[41], l[41], c[41] = 100.0, 100.0, 97.0, 97.5
    made, cost, ended = one(o, h, l, c)
    size = cl.true_range(h, l, c)[39]
    assert size == pytest.approx(1.0) and np.flatnonzero(made).tolist() == [40, 41] and len(ended) == 1
    assert made.sum() == pytest.approx(-1.0 * cl.UNIT) and cost[40] == pytest.approx(cl.SIDE * 100.5 * cl.UNIT) and cost[41] == pytest.approx(cl.SIDE * 99.5 * cl.UNIT)
    assert ended == [(41, pytest.approx((-1.0 - cl.SIDE * 200.0) / 100.5))]
    o[41], h[41] = 99.0, 99.2
    assert one(o, h, l, c)[0].sum() == pytest.approx(-1.5 * cl.UNIT)
    o[41], h[41], l[41], c[41] = 99.8, 100.0, 99.6, 99.8
    l[40] = 98.0
    assert one(o, h, l, c)[2][0][0] == 40 and one(o, h, l, c)[0].sum() == pytest.approx(-2.0 * cl.UNIT)


def test_a_break_that_fails_on_its_own_day_does_not_block_the_next_one():
    """Stopped on the day of the break; a new break ten days later is bought again."""
    o, h, l, c = flat()
    h[30], l[30] = 100.9, 98.0
    h[52], c[52] = 101.5, 101.4
    assert [d for d in np.flatnonzero(one(o, h, l, c)[1])][:2] == [30, 52]


def test_what_is_held_at_a_price_jump_is_sold_and_at_the_end_of_the_data_is_not():
    """A break on the last day; a flat stock has no N and is not bought."""
    o, h, l, c = flat(41)
    h[40], c[40] = 100.9, 100.8
    a, b = (cl.turtle_stock(o, h, l, c, np.ones(41, dtype=bool), np.zeros(41), np.zeros(41), 20, 10, False, ends=e) for e in (False, True))
    assert a[2] == [] and b[2][0][0] == 40 and b[1][40] - a[1][40] == pytest.approx(cl.SIDE * 100.8 * cl.UNIT / cl.true_range(h, l, c)[39])
    same = np.full(41, 100.0)
    high = same.copy()
    high[40] = 101.0
    assert not one(same, high, same, same)[1].any()


def test_a_gap_is_bought_and_sold_at_the_opening_price():
    """Above the break, then far below the stop."""
    o, h, l, c = flat()
    o[40] = h[40] = c[40] = 103.0
    l[40] = 102.9
    o[41] = h[41] = l[41] = c[41] = 90.0
    made, _, _ = one(o, h, l, c)
    assert made[40] == pytest.approx(0.0) and made[41] == pytest.approx(-13.0 * cl.UNIT)


def test_units_are_added_and_the_account_is_measured_against_the_average():
    """Up by one N a day: a unit each half N, four at the most. An average that rises as much leaves nothing."""
    n = 70
    c = np.r_[np.full(40, 100.0), 100.0 + np.arange(1, n - 39)]
    o, h, l = c.copy(), c + 0.5, c - 0.5
    made, cost, ended = one(o, h, l, c)
    bought = cost.sum() / cl.SIDE / cl.UNIT
    assert not ended and 3.5 * 100 < bought < 4.5 * 105 and made[50] > 0
    same = np.r_[0.0, c[1:] / c[:-1] - 1]
    assert abs(one(o, h, l, c, average=same)[0][50:]).max() < 1e-12


def test_system_one_skips_a_break_after_a_good_one_but_not_the_long_one():
    """The first break wins and ends at the ten-day low; the next break is left out, unless it is also the highest of 55 days."""
    n = 170
    c = np.concatenate([np.full(60, 100.0), np.linspace(101, 130, 30), np.linspace(129, 112, 12), np.full(30, 112.0), np.linspace(113, 118, 6), np.full(n - 138, 118.0)])
    o, h, l = c.copy(), c + 0.5, c - 0.5
    plain, skipping = one(o, h, l, c), one(o, h, l, c, skips=True)
    assert np.flatnonzero(plain[1])[-1] > 130 and np.flatnonzero(skipping[1])[-1] < 110
    high = c.copy()
    high[138:] = 140.0
    assert np.flatnonzero(one(high, high + 0.5, high - 0.5, high, skips=True)[1])[-1] == 138


def test_one_day_later_buys_at_the_next_opening_price():
    """The variant of the critic."""
    o, h, l, c = flat()
    h[40], c[40] = 100.9, 100.8
    o[41] = c[41] = 100.7
    h[41] = 100.9
    now, later = one(o, h, l, c), one(o, h, l, c, late=1)
    assert np.flatnonzero(now[1])[0] == 40 and np.flatnonzero(later[1])[0] == 41 and later[1][41] >= 0.9 * cl.SIDE * 100.7 * cl.UNIT


def test_a_split_ends_one_history_and_begins_another():
    """A price that falls to a tenth."""
    b = bars(stocks=60)
    b["S000"].iloc[200:, :4] /= 10.0
    m = cl.Market(b)
    assert [len(p) for p in cl.pieces(m, 0)] == [200, 490] and len(cl.pieces(m, 1)) == 1


def test_the_measures_are_what_their_formulas_say_and_know_no_later_day(market):
    """A few worked out by hand; other prices after the evening change nothing."""
    evenings = cl.weeks(market.index)
    x, names = cl.measures(market.f, evenings)
    assert x.shape == (len(evenings), 70, 158) and len(set(names)) == 158
    k = 40
    e, c, v, h = evenings[k], market.f["C"].iloc[:, 3], market.f["V"].iloc[:, 3], market.f["H"].iloc[:, 3]
    w = slice(e - 9, e + 1)
    say = lambda name: float(x[k, 3, names.index(name)])
    fitted = np.polyfit(np.arange(10), c.iloc[w], 1)
    assert say("ROC10") == pytest.approx(c.iloc[e - 10] / c.iloc[e], rel=1e-5) and say("BETA10") == pytest.approx(fitted[0] / c.iloc[e], rel=1e-4)
    assert say("RESI10") == pytest.approx((c.iloc[e] - np.polyval(fitted, 9)) / c.iloc[e], abs=1e-6) and say("RSQR10") == pytest.approx(np.corrcoef(np.arange(10), c.iloc[w])[0, 1] ** 2, rel=1e-4)
    assert say("IMAX10") == pytest.approx((int(h.iloc[w].to_numpy().argmax()) + 1) / 10) and say("CORR10") == pytest.approx(np.corrcoef(c.iloc[w], np.log(v.iloc[w] + 1))[0, 1], rel=1e-4)
    assert say("SUMP10") - say("SUMN10") == pytest.approx(say("SUMD10"), abs=1e-5)
    other = {key: frame.copy() for key, frame in market.f.items()}
    for frame in other.values():
        frame.iloc[e + 1:] *= 3.0
    y, _ = cl.measures(other, evenings[:k + 1])
    assert np.array_equal(x[:k + 1], y, equal_nan=True)


def test_the_model_of_a_year_does_not_see_that_year(market, monkeypatch):
    """Judged from 2024: other prices in 2024 leave the first evening of 2024 as it was said."""
    monkeypatch.setattr(cl, "JUDGED", ("2024-01", "2024-07"))
    monkeypatch.setattr(cl, "TAUGHT_FROM", "2023-07")
    monkeypatch.setattr(cl, "SHOWN", 6)
    monkeypatch.setitem(cl.MODEL, "max_iter", 5)
    evenings = cl.weeks(market.index)
    x, _ = cl.measures(market.f, evenings)
    said = cl.picks(market, x, evenings)
    first = int(np.flatnonzero(market.index[evenings].year == 2024)[0])
    assert np.isnan(said[:first]).all() and np.isfinite(said[first]).sum() == 70
    b, other = bars(), bars(9)
    cut = evenings[first] + 1
    for s in b:
        later = other[s].iloc[cut:].copy()
        later[["Open", "High", "Low", "Close"]] *= b[s]["Close"].iloc[cut - 1] / other[s]["Close"].iloc[cut - 1]
        b[s].iloc[cut:] = later
    changed = cl.Market(b)
    again = cl.picks(changed, cl.measures(changed.f, evenings)[0], evenings)
    assert np.allclose(said[first], again[first], equal_nan=True)


def test_ten_that_are_known_to_rise_gain_and_guesses_do_not(market, monkeypatch):
    """The answer itself, and chance."""
    monkeypatch.setattr(cl, "JUDGED", ("2023-08", "2024-06"))
    evenings = cl.weeks(market.index)
    came = market.moves.held(cl.WEEK)[evenings]
    made, cost, new = cl.ten_a_week(market, came, evenings)
    assert len(made) == 11 and made.min() > 5 and 0.5 < new <= 1 and 0 < cost.mean() < 2.5
    guessed = np.random.default_rng(3).random(came.shape)
    assert abs(cl.ten_a_week(market, guessed, evenings)[0].mean()) < 2 and cl.ten_a_week(market, came, evenings, late=1)[0].mean() < made.mean()
    longer = cl.ten_a_week(market, came, evenings, sessions=8)
    assert longer[0].mean() > 0 and longer[1].sum() == pytest.approx(len([e for e in evenings if market.large[e].sum() >= 60 and pd.Period("2023-08") <= market.index[e + 1].to_period("M") <= pd.Period("2024-06")]) * 2 * cl.SIDE * 5 / 8 * 100)


def test_the_look_asks_for_luck_halves_and_the_critic(monkeypatch):
    """One good rule, one of chance, one that fails a day later."""
    monkeypatch.setattr(cl, "DRAWS", 20_000)
    monkeypatch.setattr(cl, "LEVEL", 0.001)
    index = pd.period_range(*cl.JUDGED, freq="M")
    noise = np.random.default_rng(5)
    good, weak = pd.Series(1 + noise.normal(0, 1, len(index)), index), pd.Series(noise.normal(0, 1, len(index)), index)
    out = cl.look({"a": good, "b": weak, "c": good}, {"a": {"late": good}, "b": {"late": weak}, "c": {"late": good * -1}}, {k: {} for k in "abc"})
    assert [out[k]["status"] for k in "abc"] == ["CANDIDATE", "NOT SHOWN", "NOT SHOWN"] and out["c"]["critic"]["late"] < 0 and json.dumps(out)


def test_the_whole_way_on_invented_prices(monkeypatch):
    """Check and study run through and print plain figures."""
    monkeypatch.setattr(cl, "JUDGED", ("2024-01", "2024-07"))
    monkeypatch.setattr(cl, "HALF", "2024-03")
    monkeypatch.setattr(cl, "TAUGHT_FROM", "2023-07")
    monkeypatch.setattr(cl, "SHOWN", 6)
    monkeypatch.setattr(cl, "DRAWS", 200)
    monkeypatch.setitem(cl.MODEL, "max_iter", 5)
    m = cl.Market(bars())
    seen = cl.check(m)
    assert seen["months"] == 7 and seen["large_fewest"] == 70 and not seen["ready"]
    out = cl.study(m)
    assert set(out["judged"]) == {"turtle, system 1", "turtle, system 2", "qlib, ten a week"} and json.dumps(out)
    assert set(out["judged"]["turtle, system 1"]["critic"]) == {"without the best months", "one day later", "entry halved", "entry raised by half", "exit halved", "exit raised by half"}


def test_without_keys_nothing_is_read(monkeypatch):
    """It stops at once."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert cl.main(["--check"]) == 2


def test_a_week_with_a_holiday_never_holds_the_money_twice(market, monkeypatch):
    """Two evenings only four sessions apart: the first ten leave when the second come."""
    monkeypatch.setattr(cl, "JUDGED", ("2022-01", "2024-07"))
    said = np.tile(np.arange(70, dtype=float), (2, 1))
    evenings = np.array([400, 404])
    made, _, _ = cl.ten_a_week(market, said, evenings)
    level = market.moves.level
    one_way = lambda who, a, b: float((level[b, who] / level[a, who]).mean() - 1)
    ten, all_of_them = np.arange(60, 70), np.flatnonzero(market.large[400])
    taken = market.moves.open[401] & market.moves.open[405]
    assert taken[ten].all() and made.sum() / 100 == pytest.approx(one_way(ten, 401, 405) - one_way(all_of_them, 401, 405) + one_way(ten, 405, 410) - one_way(np.flatnonzero(market.large[404]), 405, 410))


def test_a_large_stock_without_a_price_is_not_counted(monkeypatch):
    """Seventy large ones, one of them without a bar for a day."""
    monkeypatch.setattr(cl, "JUDGED", ("2024-01", "2024-07"))
    b = bars()
    b["S005"] = b["S005"].drop(pd.Timestamp("2024-03-06"))
    assert cl.check(cl.Market(b))["large_fewest"] == 69
