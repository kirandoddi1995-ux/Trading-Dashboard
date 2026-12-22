"""Labels and signal checks on invented data with known answers."""
import numpy as np
import pandas as pd
import pytest

import research_labels as rl

DAYS = pd.bdate_range("2026-01-01", periods=8)


def bars(*after):
    """A signal day closing at 100, then the given (open, high, low, close) bars."""
    rows = [(100, 101, 99, 100), *after]
    return pd.DataFrame(rows, columns=["Open", "High", "Low", "Close"], index=DAYS[:len(rows)], dtype=float)


def label(*after, max_bars=3, up=2, down=1):
    """The one label for a 2% volatility: gain at 104, loss at 98."""
    b = bars(*after)
    out = rl.triple_barrier(b, [DAYS[0]], pd.Series(0.02, index=b.index), up=up, down=down, max_bars=max_bars)
    return None if out.empty else tuple(out.iloc[0][["label", "bars", "result"]])


def test_which_barrier_comes_first():
    """A gain on day 2, a loss on day 1, both in one bar (the loss counts), and time running out at the third close."""
    quiet = (100, 101, 99, 100.5)
    assert label(quiet, (101, 104, 100, 103)) == (1, 2, pytest.approx(0.04)) and label((99, 100, 98, 99)) == (-1, 1, pytest.approx(-0.02))
    assert label((100, 105, 97, 104))[0] == -1 and label(quiet, quiet, quiet) == (0, 3, pytest.approx(0.005))


def test_a_gap_past_a_barrier_exits_at_the_open():
    """Opening at 95 loses 5%, not 2%; opening at 107 gains 7%."""
    assert label((95, 96, 94, 95))[2] == pytest.approx(-0.05) and label((107, 108, 106, 107))[2] == pytest.approx(0.07)
    assert label((107, 108, 97, 100)) == (1, 1, pytest.approx(0.07))          # out at the open, so the later fall to 97 is nobody's loss
    assert label((95, 105, 94, 104)) == (-1, 1, pytest.approx(-0.05))


def test_an_unfinished_window_has_no_label_yet():
    """Two quiet days of a three-day window: left out. A barrier touched inside it is known already."""
    quiet = (100, 101, 99, 100)
    assert label(quiet, quiet) is None and label(quiet, (99, 99, 97, 98))[0] == -1


def test_the_signal_bar_itself_never_counts():
    """The signal day's own low (90) is before the purchase at its close."""
    b = bars((100, 101, 99, 100), (100, 101, 99, 100))
    b.iloc[0, 2] = 90.0
    out = rl.triple_barrier(b, [DAYS[0]], pd.Series(0.02, index=b.index), up=2, down=1, max_bars=2)
    assert out["label"].tolist() == [0] and out["end_day"].tolist() == [DAYS[2]]


def test_bad_label_input_is_refused():
    """Barriers, order, repeats, prices and volatility."""
    b, v = bars((100, 101, 99, 100)), pd.Series(0.02, index=DAYS)
    for args, kw in (((b, [DAYS[0]], v), dict(up=0, down=1, max_bars=1)), ((b, [DAYS[0]], v), dict(up=1, down=1, max_bars=0)), ((b[::-1], [DAYS[0]], v), dict(up=1, down=1, max_bars=1)),
                     ((pd.concat([b, b]).sort_index(), [DAYS[0]], v), dict(up=1, down=1, max_bars=1)), ((b.replace(101, 0), [DAYS[0]], v), dict(up=1, down=1, max_bars=1)), ((b, [DAYS[0]], v * 0), dict(up=1, down=1, max_bars=1))):
        with pytest.raises(ValueError):
            rl.triple_barrier(*args, **kw)


def test_meta_labels_ask_whether_the_trade_paid_after_costs():
    """+4% pays, +0.2% does not cover 0.3%, a loss does not."""
    t = pd.DataFrame({"entry_day": DAYS[:3], "result": [0.04, 0.002, -0.02]})
    assert rl.meta_labels(t, 0.003).tolist() == [1, 0, 0]
    with pytest.raises(ValueError):
        rl.meta_labels(t, 0.3)


def test_fractional_difference_ends_and_middle():
    """d = 1 is the ordinary difference, d = 0 the series itself. d = 0.5: weights 1, -0.5, -0.125, -0.0625 ...; with a cut at 0.1 only the first three are used."""
    s = pd.Series([1.0, 4.0, 9.0, 16.0, 25.0], index=DAYS[:5])
    assert rl.frac_diff(s, 1).tolist() == [3, 5, 7, 9] and rl.frac_diff(s, 0).tolist() == s.tolist()
    half = rl.frac_diff(s, 0.5, threshold=0.1)
    assert half.index[0] == DAYS[2] and half.iloc[0] == pytest.approx(9 - 0.5 * 4 - 0.125 * 1)
    for bad in (dict(d=3), dict(d=0.5, threshold=0), dict(d=0.3, threshold=1e-4)):
        with pytest.raises(ValueError):
            rl.frac_diff(s, **bad)
    with pytest.raises(ValueError, match="missing"):
        rl.frac_diff(s.where(s != 9), 1)


def test_residuals_remove_the_market_with_yesterdays_beta():
    """A stock that is 1.5 x the market leaves nothing. A jump on the last day stays whole and does not bend that day's own beta."""
    m = pd.Series(np.random.default_rng(1).normal(0, 0.01, 200), index=pd.bdate_range("2025-01-01", periods=200))
    s = 1.5 * m
    s.iloc[-1] += 0.10
    r = rl.residual_returns(s, m, window=60)
    assert len(r) == 140 and abs(r.iloc[:-1]).max() < 1e-12 and r.iloc[-1] == pytest.approx(0.10)
    with pytest.raises(ValueError):
        rl.residual_returns(s, m, window=5)
    for a, b in ((s[::-1], m[::-1]), (s, m[::-1]), (pd.concat([s, s[-1:]]), m)):
        with pytest.raises(ValueError, match="date order"):
            rl.residual_returns(a, b, window=60)


def test_daily_rank_correlation_and_its_summary():
    """Perfect order gives 1, reversed -1; a day with 19 stocks or no spread is left out. Mean 0 over the two. Overlapping returns shrink the t value by the square root of the overlap."""
    names = [f"S{i}" for i in range(20)]
    up = np.arange(20.0)
    scores = pd.DataFrame([up, up, up, up * 0], index=DAYS[:4], columns=names)
    forward = pd.DataFrame([up ** 3, -up, up, up], index=DAYS[:4], columns=names)
    forward.iloc[2, 0] = np.nan
    ic = rl.daily_ic(scores, forward)
    assert ic.round(9).tolist() == [1, -1] and rl.ic_summary(ic)["mean"] == pytest.approx(0)
    x = pd.Series([0.01, 0.03, 0.02, 0.04])
    one, five = rl.ic_summary(x), rl.ic_summary(x, overlap=5)
    assert one["t"] == pytest.approx(0.025 / (x.std() / 2)) and five["t"] == pytest.approx(one["t"] / 5 ** 0.5) and one["days"] == 4
    with pytest.raises(ValueError):
        rl.ic_summary(x[:1])


def test_half_life_of_a_fading_signal():
    """0.08, 0.04, 0.02 at 0, 5 and 10 sessions halves every 5. A rising, negative or two-point signal has none."""
    assert rl.half_life({0: 0.08, 5: 0.04, 10: 0.02}) == pytest.approx(5)
    assert rl.half_life({1: 0.01, 5: 0.02, 10: 0.03}) is rl.half_life({1: 0.03, 5: -0.01, 10: 0.01, 20: 0.005}) is rl.half_life({1: 0.03, 5: 0.02}) is None


def test_hurst_tells_a_random_walk_a_trend_and_a_snap_back_apart():
    """A random walk is near 0.5; steps that repeat are above; a price pulled back to its mean is below. Too little data, or a flat price, is refused."""
    rng = np.random.default_rng(0)
    walk = rng.normal(0, 0.01, 4000)
    trend, pull = np.zeros(4000), np.zeros(4000)
    for i in range(1, 4000):
        trend[i], pull[i] = 0.9 * trend[i - 1] + walk[i], 0.8 * pull[i - 1] + walk[i]
    h = {name: rl.hurst(pd.Series(100 * np.exp(x))) for name, x in (("walk", walk.cumsum()), ("trend", trend.cumsum()), ("pull", pull))}
    assert 0.45 < h["walk"] < 0.55 and h["trend"] > 0.65 and h["pull"] < 0.35
    with pytest.raises(ValueError, match="at least 400"):
        rl.hurst(pd.Series(range(1, 400)))
    with pytest.raises(ValueError, match="never moves"):
        rl.hurst(pd.Series([5.0] * 500))
