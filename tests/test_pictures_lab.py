"""PREREG37, on invented prices only."""
import json

import numpy as np
import pandas as pd
import pytest

import classics_lab as cl
import indicator_lab as il
import pictures_lab as pl
from test_classics_lab import bars
from test_scans_lab import on, stock


@pytest.fixture(scope="module")
def market() -> cl.Market:
    """One market for the tests that do not change it."""
    return cl.Market(bars())


def test_the_level_can_be_reached():
    """With no draw as good as the rule, the chance of luck is below the level."""
    assert 1 / (pl.DRAWS + 1) < pl.LEVEL == pytest.approx(3.8147e-7, rel=1e-3)


def test_a_turning_point_is_known_two_days_later():
    """The top of day 5 is no top on day 6."""
    x = np.array([1.0, 2, 3, 4, 5, 9, 5, 4, 3, 7, 3, 2, 1])
    day, price, before, _ = pl.turns(x, top=True)
    assert day[6] == -1 and np.isnan(price[6]) and (day[7], price[7]) == (5, 9.0)
    assert (day[11], price[11], before[11]) == (9, 7.0, 5) and day[10] == 5
    day, price, *_ = pl.turns(-x, top=False)
    assert (day[7], price[7]) == (5, -9.0)
    assert (pl.turns(x[:3], top=True)[0] == -1).all()


def test_the_crosses_buy_and_sell():
    """Down, up, down: one purchase on the way up, a sale on the way down; quiet volume stops the second rule."""
    c = np.r_[np.linspace(150, 100, 80), np.linspace(100, 160, 60), np.linspace(160, 90, 60)]
    buy, sell = pl.fast_cross(stock(c), 9, 21, 14)
    assert len(on(buy)) == 1 and 80 < on(buy)[0] < 110 and 140 < on(sell)[-1] < 170
    assert not pl.busy_cross(stock(c), 20, 50, 20)[0].any()
    v = np.full(len(c), 1000.0)
    v[100:125] = np.geomspace(2000, 2000 * 1.2**24, 25)
    assert len(on(pl.busy_cross(stock(c, v=v), 20, 50, 20)[0])) == 1
    buy, sell = pl.three_averages(stock(c), 9, 21)
    assert any(80 < d < 110 for d in on(buy)) and sell[170]


def test_a_pull_back_needs_a_rise_that_gets_stronger():
    """An ever faster rise with one dip to the 20-day average that closes green; the same dip in a fall says nothing."""
    c = 100 * np.exp(np.linspace(0, 1, 120) ** 2)
    b = stock(c)
    b["l"][100] = b["c"][81:101].mean() - 0.1
    assert on(pl.pull_back(b, 20, 50, 5)[0]) == [100]
    down = stock(c[::-1])
    assert not pl.pull_back(down, 20, 50, 5)[0].any() and pl.pull_back(down, 20, 50, 5)[1][-1]


def test_a_flag_breaks_out_once():
    assert len(pl.RULES) == 14 and "flag or pennant" not in pl.RULES          # left out before the look: too few trades
    """10 sessions up, 10 at rest, a close above the rest; without the pole nothing."""
    c = np.r_[np.full(30, 100.0), np.linspace(101, 120, 10), np.linspace(119, 116, 10), 122.0, 123.0]
    assert on(pl.flag(stock(c), 10, 10)[0]) == [50]
    flat = np.r_[np.full(50, 100.0), 103.0, 104.0]
    assert not pl.flag(stock(flat), 10, 10)[0].any()


def zigzag(points):
    """Closes on straight lines between (day, price) points."""
    days, prices = zip(*points, strict=True)
    return np.interp(np.arange(days[-1] + 1), days, prices)


def test_triangle_and_wedge():
    """Lower tops and higher bottoms, then up through the line; higher tops and faster rising bottoms, then down through the line."""
    c = zigzag([(0, 100), (10, 130), (20, 105), (30, 124), (40, 111), (50, 124)])
    named = on(pl.triangle(stock(c), 60)[0])
    assert len(named) == 1 and 42 < named[0] <= 50 and not pl.wedge(stock(c), 60)[0].any()
    c = zigzag([(0, 95), (6, 90), (14, 130), (22, 106), (30, 134), (37, 126), (39, 129), (50, 90)])
    named = on(pl.wedge(stock(c), 60)[0])
    assert named and named[0] > 39 and not pl.triangle(stock(c), 60)[0].any()
    assert not pl.wedge(stock(c), 10)[0].any()          # too old for a short window


def test_a_break_of_structure():
    """Rising bottoms and a close above the last top: named on that evening alone."""
    c = zigzag([(0, 100), (6, 90), (14, 110), (20, 97), (32, 121)])
    named = on(pl.structure(stock(c), 60)[0])
    assert len(named) == 1 and c[named[0]] > 110 and c[named[0] - 1] <= 110.1


def test_only_the_first_return_counts():
    """A gap of day 5 is reached on day 8 and again on day 10: bought once. A return after `keep` sessions is too late; a red day uses it up."""
    c = np.array([100, 100, 100, 100, 106, 110, 111, 112, 108, 111, 108, 112.0])
    b = stock(c, o=[100, 100, 100, 100, 100, 109, 110, 111, 107, 108, 107, 108])
    b["h"][4], b["h"][5] = 109.6, 111.0          # one gap only
    assert on(pl.value_gap(b, 20)[0]) == [8]
    assert not pl.value_gap(b, 2)[0].any()
    b["o"][8], b["h"][8] = 109.0, 109.1
    assert not pl.value_gap(b, 20)[0].any()


def test_a_demand_zone_is_the_red_candle_before_the_jump():
    """A red day, then a body far above the usual; the first dip back into the red day's range is bought."""
    c = np.r_[100 + np.tile([0.0, 0.5], 15), 99.5, 105.0, 106.0, 107.0, 100.2, 101.0]
    b = stock(c)
    b["o"][34] = 99.9
    b["l"][34] = 99.6
    assert on(pl.demand(b, 40, 20)[0]) == [34]


def test_a_sweep_closes_back_above():
    """Under the lowest low of 20 sessions and back, in a stock above its long average."""
    c = np.r_[np.linspace(100, 200, 230), np.full(25, 200.0), 200.5]
    b = stock(c)
    b["l"][255] = 199.0
    assert on(pl.sweep(b, 20, 200)[0]) == [255]
    b["c"][255], b["o"][255] = 199.4, 199.2
    assert not pl.sweep(b, 20, 200)[0].any()


def test_fibonacci_and_the_busiest_price():
    """From 100 to 200 and back to 145: between half and 61.8%. The busiest price is where the volume was."""
    c = np.r_[np.linspace(100, 200, 50), np.linspace(199, 160, 15), 152.0]
    b = stock(c)
    b["o"][65], b["l"][65] = 148.0, 145.0
    assert on(pl.fibonacci(b, 60)[0]) == [65]
    b["c"][65], b["o"][65] = 136.0, 135.0
    assert not pl.fibonacci(b, 60)[0].any()
    c = np.r_[np.linspace(100, 200, 50), np.linspace(199, 160, 15), 150.0, 165.0, 152.0]          # a red first return, up, and back again
    b = stock(c, o=np.r_[c[0], c[:-2], 151.0])
    assert not pl.fibonacci(b, 60)[0].any()
    assert pl.busiest_price(stock(np.full(70, 100.0), h=np.full(70, 100.0), l=np.full(70, 100.0)), 60)[65] == 100.0
    c = np.r_[np.linspace(100, 150, 61), 126.0]
    v = np.r_[np.full(61, 1000.0), 1000.0]
    v[30] = 50_000.0
    b = stock(c, o=np.r_[c[0], c[:-2], 124.5], v=v)
    found = pl.busiest_price(b, 60)
    assert np.isnan(found[59]) and abs(found[61] - c[30]) < 2.2
    b["l"][61] = 124.0
    assert on(pl.volume_profile(b, 60)[0]) == [61]


def test_absorption_needs_heavy_volume_and_no_progress():
    """A deep low, a small body, a close in the upper half, three times the volume."""
    c = np.r_[100 + np.tile([0.0, 1.0], 20), 98.0]
    v = np.r_[np.full(40, 1000.0), 3000.0]
    b = stock(c, o=np.r_[c[0], c[:-2], 97.8], v=v)
    b["l"][40], b["h"][40] = 93.0, 98.4
    assert on(pl.absorption(b, 20)[0]) == [40]
    b["v"][40] = 1000.0
    assert not pl.absorption(b, 20)[0].any()


def test_the_future_changes_no_evening():
    """Other prices from session 500 on: every evening before says the same."""
    b, other, mixed = bars(), bars(seed=9), {}
    for s, x in b.items():
        later = other[s].iloc[500:].copy()
        later[["Open", "High", "Low", "Close"]] *= x["Close"].iloc[499] / other[s]["Close"].iloc[499]
        mixed[s] = pd.concat([x.iloc[:500], later])
    a, z = cl.Market(b), cl.Market(mixed)
    spoke = 0
    for name, (_, _, chosen) in pl.RULES.items():
        first, second = pl.held(a, name, chosen), pl.held(z, name, chosen)
        assert (first[:498] == second[:498]).all() and not first[:il.WARM].any(), name
        spoke += bool(first.any())
    assert spoke >= len(pl.RULES) - 2


def test_the_look_and_the_check(market, monkeypatch, tmp_path, capsys):
    """On prices of chance nothing passes; the commands refuse a key and look only when the data is whole."""
    monkeypatch.setattr(cl, "JUDGED", ("2023-01", "2024-07"))
    monkeypatch.setattr(cl, "HALF", "2023-10")
    monkeypatch.setattr(pl, "DRAWS", 300)
    found = pl.study(market)["judged"]
    assert set(found) == set(pl.RULES) and {v["status"] for v in found.values()} == {"NOT SHOWN"}
    for name, (_, _, chosen) in pl.RULES.items():
        assert len(found[name]["critic"]) == 4 + 2 * len(chosen)
        assert found[name]["a_month"] == pytest.approx(found[name]["described"]["before_cost"] - found[name]["described"]["cost"], abs=2e-4)
    target = tmp_path / "bars.parquet"
    pd.concat(bars(), names=["stock", "day"]).to_parquet(target)
    for name in ("DATABASE_URL", "UPSTOX_ANALYTICS_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    capsys.readouterr()
    assert pl.main(["--check", "--bars", str(target)]) == 0
    seen = json.loads(capsys.readouterr().out)
    assert seen["ready"] is False and set(seen["trades"]) == set(found) and "judged" not in seen
    assert pl.main(["--study", "--bars", str(target)]) == 1 and capsys.readouterr().out == ""
    monkeypatch.setenv("DATABASE_URL", "postgres://secret")
    assert pl.main(["--check", "--bars", str(target)]) == 1
