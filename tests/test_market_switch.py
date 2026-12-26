"""PREREG16's program on invented months: no figure of the library is in here."""
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import market_switch as ms


def months(returns, start="2000-01"):
    """A row of monthly returns."""
    return pd.Series(returns, index=pd.period_range(start, periods=len(returns), freq="M"), dtype=float)


def test_the_reading_decides_the_next_month_only():
    """Twelve good months, a crash, a recovery: the crash itself is held, the month after it is not; the future changes nothing."""
    market = months([0.01] * 12 + [-0.30] + [0.20] * 6)
    held = ms.in_stocks(market)
    assert held.index[0] == pd.Period("2000-11") and held["2001-01"] and not held["2001-02"] and held.iloc[-1]
    other = market.copy()
    other["2001-02":] = -0.5
    assert ms.in_stocks(other)[:"2001-02"].equals(held[:"2001-02"])


def test_fall_and_growth():
    """Up 10%, down 50%, up 20%: the deepest fall is 50%. Twelve months of 1% are 12.68% a year."""
    assert ms.deepest(months([0.1, -0.5, 0.2])) == pytest.approx(50.0) and ms.deepest(months([-0.2, 0.1])) == pytest.approx(20.0)
    assert ms.a_year(months([0.01] * 12)) == pytest.approx(12.6825, abs=1e-3)


def test_each_change_is_paid_and_a_long_slide_is_protected():
    """Two long slides, one in each half: the switch protects, and beats holding less. Its growth carries the cost of every change, not of the first purchase."""
    slide = [0.02] * 30 + [-0.06] * 15 + [0.03] * 15
    market = months(slide * 2)
    held = ms.in_stocks(market)
    stocks, cash = market[held.index], months([0.004] * len(market))[held.index]
    free, dear = (ms.judge(stocks, cash, held, cost, 1) for cost in (0.0, 0.01))
    assert ms.judge(*(pd.concat([s] * 4, ignore_index=True) for s in (stocks, cash, held)), 0.0, 1)["PAYS"]          # the same slides often enough
    assert free["PROTECTS"] and free["changes"] == int(held.ne(held.shift()).iloc[1:].sum()) > 0
    years = len(held) / 12
    assert (1 + dear["growth_a_year"]["switch"] / 100) ** years == pytest.approx((1 + free["growth_a_year"]["switch"] / 100) ** years * 0.99 ** free["changes"])
    assert free["deepest_fall"]["switch"] < free["deepest_fall"]["less"] < free["deepest_fall"]["always"] and free["gain_a_month"] == pytest.approx(np.mean([*[free["gain_by_half"][0]] * (len(held) // 2), *[free["gain_by_half"][1]] * (len(held) - len(held) // 2)]))


def test_a_sudden_fall_is_not_protected():
    """A single bad month out of nowhere hits both; what follows is missed: neither question is answered with yes."""
    market = months(([0.01] * 40 + [-0.35] + [0.15] * 4) * 4)
    held = ms.in_stocks(market)
    out = ms.judge(market[held.index], months([0.0] * len(market))[held.index], held, 0.0025, 1)
    assert not out["PROTECTS"] and not out["PAYS"] and out["worst_months"][0][1:] == [-35.0, "stocks"]


def test_the_files_must_hold_the_same_whole_months(tmp_path, capsys):
    """Percent become fractions and the market gets its bank rate back; a gap, a blank or other months are refused. The program prints one line."""
    n = 60
    days = [str(m) for m in pd.period_range("2000-01", periods=n, freq="M")]
    a, b = tmp_path / "a.csv", tmp_path / "b.csv"
    first = pd.DataFrame({"Date": days, "SMB": 0.0, "HML": 0.0, "WML": 0.0, "MF": np.linspace(-3, 4, n), "RF": 0.5})
    second = pd.DataFrame({"Date": days, "Portfolio WB returns (%)": 1.0, "Portfolio WS returns (%)": 2.0})
    first.to_csv(a, index=False)
    second.to_csv(b, index=False)
    assert ms.read(a, b).iloc[0].tolist() == pytest.approx([-0.025, 0.02, 0.005])
    assert ms.main([str(a), str(b)]) == 0 and json.loads(capsys.readouterr().out)["months"] == n - ms.MEAN_MONTHS
    first.assign(MF=first["MF"].where(first.index > 0)).to_csv(a, index=False)
    assert str(ms.read(a, b).index[0]) == "2000-02"          # only a blank at the very beginning is let go
    first.to_csv(a, index=False)
    second.assign(**{"Portfolio WS returns (%)": second["Portfolio WS returns (%)"].where(second.index > 0)}).to_csv(b, index=False)
    with pytest.raises(ValueError, match="without a figure"):          # only the market's blank is the known one
        ms.read(a, b)
    second.to_csv(b, index=False)
    first.assign(MF=first["MF"].where(first.index != 9)).to_csv(a, index=False)
    with pytest.raises(ValueError, match="without a figure"):
        ms.read(a, b)
    first.to_csv(a, index=False)
    second.iloc[1:].to_csv(b, index=False)
    with pytest.raises(ValueError, match="different months"):
        ms.read(a, b)
    second.drop(5).to_csv(b, index=False)
    with pytest.raises(ValueError, match="missing"):
        ms.read(a, b)
    second.assign(**{"Portfolio WS returns (%)": np.nan}).to_csv(b, index=False)
    with pytest.raises(ValueError, match="without a figure"):
        ms.read(a, b)


def test_the_registered_rules_match_the_code():
    """The document names the numbers the code uses."""
    text = (Path(ms.__file__).parent / "PREREG16_MARKET_SWITCH_2026-12-26.md").read_text(encoding="utf-8")
    assert all(x in text for x in ("last 10 month-ends", "0.25% of all the money for `market`, 0.50% for `small_winners`", "blocks 6, 12 and 24", "1.25% and 98.75%", *map(str, ms.SEEDS.values()), "at least a quarter smaller", "at most 1 point lower"))
    assert (ms.MEAN_MONTHS, ms.COST, ms.BLOCKS, ms.POINTS, ms.SMALLER, ms.GROWTH_LOST) == (10, {"market": 0.0025, "small_winners": 0.005}, (6, 12, 24), (1.25, 98.75), 0.75, 1.0)
