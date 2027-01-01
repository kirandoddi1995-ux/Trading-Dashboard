"""The fixed mix: a second plain count, a hidden pattern, and nothing from later days."""
import numpy as np
import pandas as pd
import pytest

import fixed_mix as fm


def _prices(seed=1, n=1600):
    """Made-up prices over about six years."""
    rng, days = np.random.default_rng(seed), pd.bdate_range("2013-01-01", periods=n)
    x = pd.DataFrame({"shares": np.exp(np.cumsum(rng.normal(3e-4, .01, n))), "gold": np.exp(np.cumsum(rng.normal(2e-4, .008, n)))}, index=days)
    return x.assign(safe=fm.safe_line(days, pd.Series(0.5, index=pd.period_range("2012-12", "2030-01", freq="M"))))


def test_line_is_the_plain_count():
    """Counted pot by pot with money, not units."""
    p, mix = _prices(), fm.MIXES["M2"]
    money, out, before = dict(mix), [], None
    for day, row in p.iterrows():
        if before is not None:
            money = {k: money[k] * row[k] / before[1][k] for k in mix}
            if day.month == 4 and before[0].month != 4:
                whole = sum(money.values())
                whole -= fm.COST * sum(abs(whole * mix[k] - money[k]) for k in mix)
                money = {k: whole * mix[k] for k in mix}
        out.append(sum(money.values()))
        before = (day, row)
    assert np.allclose(fm.line(p, mix, 4), out)


def test_nothing_from_later_days_and_safe_grows_by_its_rate():
    """A changed future leaves the past alone; twelve whole months at 0.5% make 6.17%."""
    p, q = _prices(), _prices()
    q.iloc[900:, :2] *= 3
    assert np.allclose(fm.line(p, fm.MIXES["M1"], 7)[:900], fm.line(q, fm.MIXES["M1"], 7)[:900])
    last = p["safe"].groupby(p.index.to_period("M")).last()
    assert last.iloc[24] / last.iloc[12] == pytest.approx(1.005**12)
    with pytest.raises(ValueError):
        fm.safe_line(p.index, pd.Series([0.5], index=pd.period_range("2013-01", "2013-01", freq="M")))


def test_finds_a_mix_that_helps_and_not_one_that_does_not():
    """Gold that rises when shares fall protects; gold that is the shares again does not beat the same shares with the safe part."""
    days = pd.bdate_range("2012-01-02", "2020-12-31")
    fall = np.sin(np.linspace(0, 12 * np.pi, len(days)))
    grow = np.linspace(0, .9, len(days))
    p = pd.DataFrame({"shares": np.exp(grow + .3 * fall), "gold": np.exp(grow - .3 * fall)}, index=days)
    p["safe"] = fm.safe_line(days, pd.Series(0.5, index=pd.period_range("2011-12", "2021-01", freq="M")))
    assert fm.look(p, fm.MIXES["M2"])["PROTECTS"]
    assert not fm.look(p.assign(gold=p["shares"]), fm.MIXES["M2"])["PROTECTS"]
    assert not fm.look(p.assign(gold=p["shares"]), fm.MIXES["M2"])["PAYS"]


def test_each_of_the_twelve_is_judged_by_itself():
    """The middle of twelve summaries, not a summary of middles; a day on which one fund has no price does not count."""
    p = _prices()
    out = fm.look(p, fm.MIXES["M2"])
    month = lambda x: np.log(x.groupby(x.index.to_period("M")).last()).diff().dropna()          # noqa: E731
    leads = [month(fm.line(p, fm.MIXES["M2"], k)) - month(p["shares"]) for k in range(1, 13)]
    cut = fm.HALF.to_period("M")
    assert out["halves, % a month"][0] == pytest.approx(np.median([x[x.index < cut].mean() * 100 for x in leads]))
    q = p.copy()
    q.iloc[700, 1] = np.nan
    assert fm.look(q, fm.MIXES["M2"]) == fm.look(p.drop(p.index[700]), fm.MIXES["M2"])
