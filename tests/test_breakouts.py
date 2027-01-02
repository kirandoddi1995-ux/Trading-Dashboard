"""breakouts.py (the same file on main): the counts a second time by hand, nothing read ahead, splits and missing days, and the shares."""
import numpy as np
import pandas as pd
import pytest

import breakouts as bo


def frames(sessions=200, names=12, seed=5):
    """(open, high, close) of wandering stocks."""
    rng, days = np.random.default_rng(seed), pd.bdate_range("2026-06-01", periods=sessions)
    close = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0, .02, (sessions, names)), axis=0)), index=days, columns=[f"S{i:02d}" for i in range(names)])
    opens = close.shift().fillna(100.0) * (1 + rng.normal(0, .004, close.shape))
    return opens, np.maximum(opens, close) * 1.003, close


def by_hand(o, h, c):
    """The same counts with loops."""
    out, new = {}, {}
    for s in c:
        new[s] = [t >= 63 and c[s].iloc[t] > max(h[s].iloc[t - 63:t]) for t in range(len(c))]
    for d in range(5, len(c)):
        t, row = d - 5, [0, 0, 0, 0]
        for s in c:
            if t >= 64:
                good = c[s].iloc[d] / o[s].iloc[t + 1] - 1 > .005
                fresh = new[s][t] and not any(new[s][t - 20:t])
                row = [row[0] + fresh, row[1] + (fresh and good), row[2] + 1, row[3] + good]
        out[c.index[d]] = row
    return out


def test_the_counts_agree_with_a_count_by_hand():
    """Every session's four counts, and the day of the breakouts beside them."""
    o, h, c = frames()
    found, hand = bo.counts(o, h, c), by_hand(o, h, c)
    assert found["n"].sum() > 15 and 0 < found["won"].sum() < found["n"].sum()
    for day, row in found.iterrows():
        assert [row[k] for k in bo.COUNTS] == hand[day], day
    assert (found["signal"] == pd.Series(c.index, index=c.index).shift(5)[found.index]).all()


def test_a_day_knows_nothing_after_itself_and_a_split_or_a_gap_takes_the_stock_out():
    """Cutting the future off changes nothing; a halved price is out from the first judgement it touches until its 63 days are over."""
    o, h, c = frames()
    whole, short = bo.counts(o, h, c), bo.counts(o[:150], h[:150], c[:150])
    pd.testing.assert_frame_equal(whole.loc[short.index].drop(columns="signal"), short.drop(columns="signal"))
    for x in (o, h, c):
        x.iloc[120:, 0] /= 2          # a split that was not put right
    split = bo.counts(o, h, c)
    lost = (whole["all"] - split["all"])
    assert lost.iloc[:120 - 5].eq(0).all() and lost.loc[c.index[120]:c.index[120 + 5 + 63]].eq(1).all() and lost.loc[c.index[120 + 5 + 64]:].eq(0).all()
    o, h, c = frames()
    c.iloc[130, 1] = np.nan
    assert bo.counts(o, h, c).loc[c.index[131], "all"] == 11
    inside = c.notna()
    inside.iloc[:, 2:] = False
    assert bo.counts(*frames(), inside)["all"].max() == 2


def test_pooled_needs_enough_and_weighs_the_average_stock_by_the_breakouts():
    """40 breakouts: 16 worked; the average stock counts 30 times with 80% and 10 times with 20%."""
    rows = [{"n": 30, "won": 15, "all": 100, "all_won": 80}, {"n": 10, "won": 1, "all": 100, "all_won": 20}, {"n": 0, "won": 0, "all": 100, "all_won": 99}]
    got = bo.pooled(rows)
    assert got == {"n": 40, "sessions": 3, "worked": 40.0, "average": pytest.approx(65.0)}
    assert bo.pooled(rows[1:])["worked"] is None and bo.pooled([])["n"] == 0
    found = bo.usual(pd.DataFrame(rows[:1] * 25))
    assert found["windows"] == 6 and found["worked"] == [50.0] * 3 and found["lead"] == [-30.0] * 3 and found["behind"] == 100.0 and found["breakouts"] == 750
