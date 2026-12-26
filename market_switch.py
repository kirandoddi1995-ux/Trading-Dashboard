"""PREREG16: does leaving stocks for cash protect when the whole market is weak? Rules fixed in PREREG16_MARKET_SWITCH_2026-12-26.md.

Reads two monthly files of the IIM Ahmedabad library from the paths given (not in the repository); prints one JSON line. No network, no database, no order.
Failure model (written before the code):
- The switch could know the month it is used on: the reading of a month-end decides the NEXT month only (tested by changing the future).
- A missing or doubled month would shift everything: the months must be all there, in order, and the same in both files.
- "Smaller falls" can come from holding less, not from the rule: compared with always holding the switch's own average share.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from typing import Any

import numpy as np
import pandas as pd

import ranked_lists as rl

MEAN_MONTHS, COST, BLOCKS, POINTS = 10, {"market": 0.0025, "small_winners": 0.0050}, (6, 12, 24), (1.25, 98.75)
SEEDS = {"market": 20261231, "small_winners": 20270101}
SMALLER, GROWTH_LOST, WORST = 0.75, 1.0, 5


def read(factors: str, sizes: str) -> pd.DataFrame:
    """The months by period: `market`, `small_winners` and `cash`, as fractions."""
    a, b = (pd.read_csv(path, index_col=0) for path in (factors, sizes))
    for table in (a, b):
        table.index = pd.PeriodIndex(table.index, freq="M")
        if not table.index.equals(pd.period_range(table.index[0], table.index[-1], freq="M")):
            raise ValueError("a month is missing, doubled or out of order")
    if not a.index.equals(b.index):
        raise ValueError("the two files have different months")
    small = next(c for c in b if "WS" in c)
    out = pd.DataFrame({"market": a["MF"] + a["RF"], "small_winners": b[small], "cash": a["RF"]}).astype(float) / 100.0
    out = out.iloc[1:] if np.isnan(out["market"].iloc[0]) and not np.isnan(out["small_winners"].iloc[0]) else out          # the library's first month has no market figure
    if out.isna().any().any():
        raise ValueError("a month without a figure")
    return out


def in_stocks(market: pd.Series) -> pd.Series:
    """Whether each month is held in stocks: the month-end before lies above the mean of its last MEAN_MONTHS month-ends. The first ones have no reading."""
    level = (1.0 + market).cumprod()
    return (level > level.rolling(MEAN_MONTHS).mean()).astype(float).where(level.rolling(MEAN_MONTHS).count() == MEAN_MONTHS).shift().dropna().eq(1.0)


def deepest(returns: pd.Series) -> float:
    """The deepest fall from a high, in %."""
    level = np.concatenate([[1.0], (1.0 + returns).cumprod()])
    return float((1.0 - level / np.maximum.accumulate(level)).max() * 100.0)


def a_year(returns: pd.Series) -> float:
    """Growth a year, in %."""
    return float((np.prod(1.0 + returns) ** (12.0 / len(returns)) - 1.0) * 100.0)


def judge(stocks: pd.Series, cash: pd.Series, held: pd.Series, cost: float, seed: int) -> dict[str, Any]:
    """Both registered questions for one portfolio, and what is described beside them."""
    changes = held.ne(held.shift()).iloc[1:]          # the first purchase is made with and without the switch
    paid = changes.reindex(held.index, fill_value=False) * cost
    switched = (1.0 - paid) * (1.0 + stocks.where(held, cash)) - 1.0
    share = float(held.mean())
    less = share * stocks + (1.0 - share) * cash
    half = len(held) // 2
    halves = [slice(0, half), slice(half, None)]
    ways = {"always": stocks, "switch": switched, "less": less}
    falls = {name: [deepest(r.iloc[h]) for h in halves] for name, r in ways.items()}
    growth = {name: a_year(r) for name, r in ways.items()}
    gain = (np.log1p(switched) - np.log1p(stocks)) * 100.0
    low, high = rl.interval(gain.to_numpy(), BLOCKS, seed, POINTS)
    mean = [float(gain.iloc[h].mean()) for h in halves]
    protects = all(s <= SMALLER * a and s < c for s, a, c in zip(falls["switch"], falls["always"], falls["less"])) and growth["switch"] >= growth["always"] - GROWTH_LOST
    return {"PROTECTS": protects, "PAYS": bool(low > 0 and min(mean) > 0), "deepest_fall_by_half": falls, "deepest_fall": {name: deepest(r) for name, r in ways.items()}, "growth_a_year": growth,
            "growth_by_half": {name: [a_year(r.iloc[h]) for h in halves] for name, r in ways.items()}, "gain_a_month": float(gain.mean()), "interval": [low, high], "gain_by_half": mean,
            "in_stocks": share, "changes": int(changes.sum()), "worst_months": [[str(m), round(float(x) * 100.0, 1), "stocks" if held[m] else "cash"] for m, x in stocks.nsmallest(WORST).items()]}


def study(months: pd.DataFrame) -> dict[str, Any]:
    """The look."""
    held = in_stocks(months["market"])
    used = months.loc[held.index]
    return {"version": "prereg16-v1", "months": len(held), "first": str(held.index[0]), "second_half_from": str(held.index[len(held) // 2]), "last": str(held.index[-1]),
            **{name: judge(used[name], used["cash"], held, cost, SEEDS[name]) for name, cost in COST.items()}}


def main(argv: Sequence[str] | None = None) -> int:
    """CLI: the two files."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("factors")
    parser.add_argument("sizes")
    args = parser.parse_args(argv)
    print(json.dumps(study(read(args.factors, args.sizes)), sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
