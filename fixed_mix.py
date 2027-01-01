"""PREREG43: a fixed mix of shares, gold and a safe part, put right once a year; rules fixed in PREREG42_43_SMALL_MONEY_AND_MIX_2027-01-01.md before any result. Research only: it reads and stores nothing; the caller gives closing prices and the monthly bank rate.

Failure model (written before the code):
- One lucky month of the year for putting it right: all twelve are tried and the middle one counts.
- Any mix falls less because it holds fewer shares: the same share of shares with the rest in the safe part stands beside it.
- A monthly rate known only at the month's end is no price to trade on: it only grows the safe part, day by day, by the same factor.
- A gap in one fund's prices must not look like a fall: only days on which both funds have a price count.
"""
from __future__ import annotations

from collections.abc import Mapping

import numpy as np
import pandas as pd

import ranked_lists

COST, HALF, LEVEL, BLOCKS, SEED = 0.0015, pd.Timestamp("2016-03-01"), 0.01, (6, 12, 24), 20270102
MIXES = {"M1": {"shares": 0.70, "gold": 0.15, "safe": 0.15}, "M2": {"shares": 0.48, "gold": 0.20, "safe": 0.32}}


def safe_line(days: pd.DatetimeIndex, monthly: pd.Series) -> pd.Series:
    """The safe part as a price: each month's rate (in %, by period) spread evenly over the days of that month in `days`."""
    month = days.to_period("M")
    missing = month.unique().difference(monthly.index)
    if len(missing):
        raise ValueError(f"no bank rate for {missing[0]}")
    n = pd.Series(1, index=days).groupby(month).transform("sum").to_numpy()
    grow = np.log1p(monthly.reindex(month).to_numpy() / 100.0) / n
    return pd.Series(np.exp(np.cumsum(np.r_[0.0, grow[1:]])), index=days)


def line(prices: pd.DataFrame, mix: Mapping[str, float], month: int | None) -> pd.Series:
    """The money's worth each day, 1 at the start; put right at the close of the first session of `month` each year (None: never), less the cost of what is moved."""
    names = list(mix)
    p, part = prices[names].to_numpy(), np.array([mix[k] for k in names])
    when, new = prices.index, np.zeros(len(prices), dtype=bool)
    if month is not None:
        new = (when.month == month) & (np.r_[0, when.month[:-1]] != month)
        new[0] = False
    units, out = part / p[0], np.zeros(len(p))
    for d in range(len(p)):
        worth = units * p[d]
        if new[d]:
            whole = worth.sum()
            whole -= COST * np.abs(whole * part - worth).sum()
            units = whole * part / p[d]
            worth = units * p[d]
        out[d] = worth.sum()
    return pd.Series(out, index=when)


def a_year(x: pd.Series) -> float:
    """Growth a year in %."""
    return float((x.iloc[-1] / x.iloc[0]) ** (365.25 / (x.index[-1] - x.index[0]).days) - 1) * 100.0


def fall(x: pd.Series) -> float:
    """The deepest fall from a high, in %."""
    return float((1 - x / x.cummax()).max() * 100.0)


def look(prices: pd.DataFrame, mix: Mapping[str, float]) -> dict[str, object]:
    """The registered look at one mix; every figure is the middle one of the twelve months of the year."""
    prices = prices.dropna()
    alone, plain = prices["shares"] / prices["shares"].iloc[0], {"shares": mix["shares"], "safe": 1 - mix["shares"]}
    halves = (prices.index < HALF, prices.index >= HALF)
    mine, other = ([line(prices, m, k) for k in range(1, 13)] for m in (mix, plain))
    mid = lambda f, lines: float(np.median([f(x) for x in lines]))          # noqa: E731
    monthly = lambda x: np.log(x.groupby(x.index.to_period("M")).last()).diff().dropna()          # noqa: E731
    leads = [monthly(x) - monthly(alone) for x in mine]          # each of the twelve by itself: a median month by month would be a mix nobody can hold
    low = mid(lambda x: ranked_lists.interval(x.to_numpy() * 100, BLOCKS, SEED, (1.0, 99.0))[0], leads)
    cut = HALF.to_period("M")
    parts = (mid(lambda x: x[x.index < cut].mean() * 100, leads), mid(lambda x: x[x.index >= cut].mean() * 100, leads))
    falls = [[mid(lambda x, h=h: fall(x[h]), lines) for lines in (mine, other)] + [fall(alone[h])] for h in halves]
    growth = mid(a_year, mine)
    return {"growth": growth, "growth range": (min(map(a_year, mine)), max(map(a_year, mine))), "shares alone": a_year(alone), "without gold": mid(a_year, other), "fall": mid(fall, mine), "fall range": (min(map(fall, mine)), max(map(fall, mine))),
            "fall, shares alone": fall(alone), "fall, without gold": mid(fall, other), "falls by half (mix, without gold, shares alone)": falls, "lowest point, % a month": low, "halves, % a month": parts,
            "PROTECTS": all(m <= 0.75 * s and m < o for m, o, s in falls) and growth >= a_year(alone) - 1.0, "PAYS": growth > a_year(alone) and low > 0 and min(parts) > 0}
