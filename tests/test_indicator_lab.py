"""PREREG34, on invented prices only."""
import json

import numpy as np
import pandas as pd
import pytest

import classics_lab as cl
import indicator_lab as il
from test_classics_lab import DAYS, bars


@pytest.fixture(scope="module")
def market() -> cl.Market:
    """One market for the tests that do not change it."""
    return cl.Market(bars())


def line(*parts):
    """Open, high, low and close of a stock whose closes run along straight pieces: (to, days)."""
    c = [100.0]
    for to, days in parts:
        c += list(np.linspace(c[-1], to, days + 1)[1:])
    c = np.array(c)
    o = np.r_[c[0], c[:-1]]
    return [pd.Series(x) for x in (o, np.maximum(o, c) + 0.1, np.minimum(o, c) - 0.1, c)]


@pytest.mark.parametrize("rule", ["averages cross", "supertrend", "adx"])
def test_a_trend_is_bought_after_it_began_and_left_after_it_ended(rule):
    """Down to 80, up to 160, down to 100: one purchase in the rise, one sale in the last fall."""
    buy, sell = il.SIGNALS[rule](*line((80, 100), (160, 100), (100, 100)), **il.RULES[rule])
    first = [int(d) for d in np.flatnonzero(buy) if d > 60]
    assert len(first) == 1 and 100 < first[0] < 150
    last = [int(d) for d in np.flatnonzero(sell) if d > first[0]]
    assert len(last) == 1 and 200 < last[0] < 250
    held = il.held_evenings(buy, sell)
    assert held[first[0]] and held[last[0] - 1] and not held[last[0]]


def test_the_adx_rule_needs_a_strong_trend():
    """The same cross, with a level no trend reaches."""
    assert not il.adx(*line((80, 100), (160, 100)), length=14, level=101)[0].any()


def test_an_engulfing_candle_covers_the_red_body_above_the_long_average():
    """Red 110 to 109, green 108.9 to 110.1; not when it is short, not below the average."""
    o, h, l, c = line((110, 30))
    n = len(c)
    o, c = pd.Series(np.r_[o, 110.0, 108.9]), pd.Series(np.r_[c, 109.0, 110.1])
    look = lambda oo, cc: np.flatnonzero(il.engulfing(oo, oo, oo, cc, mean=20, sessions=5)[0]).tolist()
    assert look(o, c) == [n + 1]
    assert look(o, c.replace(110.1, 109.9)) == [] and look(o.replace(108.9, 109.05), c) == []
    low = c - 200 * (c.index < n)          # everything before stands far above
    assert look(o, c + 0) == [n + 1] and look(o + 0, pd.Series(np.r_[np.full(n, 500.0), 109.0, 110.1])) == [] and len(low) == n + 2


def test_a_signal_while_it_is_held_changes_nothing_and_time_ends_it():
    """Held for three sessions; or to the sale; or to the end."""
    buy, sell = np.zeros(12, dtype=bool), np.zeros(12, dtype=bool)
    buy[[2, 3, 7]], sell[[5]] = True, True
    assert np.flatnonzero(il.held_evenings(buy, sell, 3)).tolist() == [2, 3, 4, 7, 8, 9]
    assert np.flatnonzero(il.held_evenings(buy, sell)).tolist() == [2, 3, 4, 7, 8, 9, 10, 11]


def test_the_future_does_not_change_what_is_held(market):
    """Other prices from session 500 on: every evening before is the same. Nothing is bought early or outside the 500."""
    b = bars()
    other = bars(seed=9)
    mixed = {s: pd.concat([x.iloc[:500], other[s].iloc[500:] * (x["Close"].iloc[499] / other[s]["Close"].iloc[499])]) for s, x in b.items()}
    changed = cl.Market(mixed)
    for rule, chosen in il.RULES.items():
        a, z = il.holdings(market, rule, chosen), il.holdings(changed, rule, chosen)
        assert a.any() and not a[:il.WARM].any() and (a[:498] == z[:498]).all() and (a[498:] != z[498:]).any()
        begun = a & ~np.vstack([np.zeros((1, a.shape[1]), dtype=bool), a[:-1]])
        assert not (begun & ~market.all).any()
        late = il.holdings(market, rule, chosen, late=1)
        assert late.sum() == pytest.approx(a.sum(), rel=0.05) and (late[1:-2] == a[:-3]).mean() > 0.97


def test_a_day_later_is_a_day_of_the_market():
    """A stock without a bar on the day after its signal is still bought on the day that was looked at."""
    b = bars()
    first = il.holdings(cl.Market(b), "averages cross", il.RULES["averages cross"])
    d, s = next((d, s) for s in range(70) for d in np.flatnonzero(first[1:, s] & ~first[:-1, s]) + 1 if 210 < d < 600)
    b[f"S{s:03}"] = b[f"S{s:03}"].drop(DAYS[d + 1])
    late = il.holdings(cl.Market(b), "averages cross", il.RULES["averages cross"], late=1)[:, s]
    assert not late[d] and late[d + 1]


def test_the_factor_need_not_be_whole():
    """1.5 and 4.5, days stay whole."""
    found = il.other_settings(il.RULES["supertrend"])
    assert [s["factor"] for s in found.values()] == [3, 3, 1.5, 4.5] and [s["length"] for s in found.values()] == [5, 15, 10, 10]


def test_the_money_is_counted_by_hand(market, monkeypatch):
    """One stock over three sessions: a twentieth of the money, against the average, bought and sold once."""
    monkeypatch.setattr(cl, "JUDGED", ("2022-01", "2024-07"))
    step, average = il.returns(market)
    hold = np.zeros(market.c.shape, dtype=bool)
    hold[400:403, 5] = True
    level = market.moves.level
    assert step[400, 5] == pytest.approx(level[402, 5] / level[401, 5] - 1)
    assert average[400] == pytest.approx(step[400, market.all[400]].mean())
    got = il.money(market, hold, step, average)
    assert got["made"].sum() == pytest.approx(100 * (step[400:403, 5] - average[400:403]).sum() / 20) and got["cost"].sum() == pytest.approx(100 * 2 * cl.SIDE / 20)
    assert got["whole"].sum() == pytest.approx(step[400:403, 5].sum() / 20 - 2 * cl.SIDE / 20) and np.argmax(np.abs(got["gave"])) == 5 and np.flatnonzero(got["whole"]).tolist() == [401, 402, 403, 404]
    monkeypatch.setattr(cl, "JUDGED", ("2024-01", "2024-07"))
    assert not il.money(market, hold, step, average)["gave"].any()          # another time than the judged one
    monkeypatch.setattr(cl, "JUDGED", ("2022-01", "2024-07"))
    one = il.trades(market, hold, average).iloc[0]
    gain = level[404, 5] / level[401, 5] - 1
    assert one["sessions"] == 3 and one["result"] == pytest.approx(100 * (gain - 0.004)) and one["against"] == pytest.approx(100 * (gain - 0.004 - (np.prod(1 + average[400:403]) - 1)))
    whole = il.money(market, market.all, step, average)["made"]
    assert whole.abs().max() < 1e-9          # to hold all is to be the average


def test_a_price_jump_ends_a_position(monkeypatch):
    """A rise that is cut by a step the provider missed."""
    b = bars()
    o, h, l, c = (x.to_numpy() for x in line((80, 250), (200, 439)))
    c, o, h, l = (np.where(np.arange(690) >= 450, x / 5, x) for x in (c, o, h, l))
    b["S003"] = pd.DataFrame({"Open": o, "High": h, "Low": l, "Close": c, "Volume": 9e8}, index=DAYS)
    hold = il.holdings(cl.Market(b), "averages cross", il.RULES["averages cross"])[:, 3]
    assert hold[400:450].all() and not hold[450:650].any()


def test_the_look_and_the_check(market, monkeypatch, tmp_path, capsys):
    """On prices of chance no rule passes; the commands take the bars from the file, refuse a key, and look only when the data is whole."""
    monkeypatch.setattr(cl, "JUDGED", ("2023-01", "2024-07"))
    monkeypatch.setattr(cl, "HALF", "2023-10")
    monkeypatch.setattr(il, "DRAWS", 400)
    found = il.study(market)
    assert set(found["judged"]) == set(il.RULES) and found["months"] == 19 and {v["status"] for v in found["judged"].values()} == {"NOT SHOWN"}
    for rule, v in found["judged"].items():
        assert len(v["critic"]) == 4 + 2 * len(il.RULES[rule]) and v["described"]["trades"] > 20 and v["a_month"] == pytest.approx(v["described"]["before_cost"] - v["described"]["cost"], abs=2e-4)
    target = tmp_path / "bars.parquet"
    pd.concat(bars(), names=["stock", "day"]).to_parquet(target)
    for name in ("DATABASE_URL", "UPSTOX_ANALYTICS_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    capsys.readouterr()
    assert il.main(["--check", "--bars", str(target)]) == 0
    seen = json.loads(capsys.readouterr().out)
    assert seen["ready"] is False and set(seen["trades"]) == set(il.RULES) and "judged" not in seen
    assert il.main(["--study", "--bars", str(target)]) == 1 and capsys.readouterr().out == ""
    monkeypatch.setenv("DATABASE_URL", "postgres://secret")
    assert il.main(["--check", "--bars", str(target)]) == 1
    import funds_lab
    asked = []
    monkeypatch.setattr(funds_lab, "read", asked.append)
    assert il.main(["--read", "--bars", str(target)]) == 0 and asked == [target]
